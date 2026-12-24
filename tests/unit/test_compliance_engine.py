"""The verdict, and how many unusable records it would take to change it."""

import itertools
import subprocess
import sys
from datetime import date
from fractions import Fraction

import pytest

from hospitalops.compliance.engine import (
    Verdict,
    check,
    judge,
    needed_to_change,
    one_decimal,
)
from hospitalops.compliance.policy import Policy, PolicyError
from tests.compliance_data import POLICY, in_month, many, placed, raw, rules_with

JUNE = date(2026, 6, 1)


def verdict(on_time: int, late: int, unusable: int = 0, unassigned: int = 0) -> Verdict:
    return judge(POLICY, "ORTH", JUNE, placed(on_time, late, unusable), unassigned)


@pytest.mark.parametrize(
    ("counts", "compliance", "completeness", "result", "severity"),
    [
        ((121, 16, 6), "88.3", "95.8", "COMPLIANT", None),
        ((87, 33, 8), "72.5", "93.8", "VIOLATION", "MAJOR"),
        ((97, 10, 24), "90.7", "81.7", "INDETERMINATE", None),
    ],
)
def test_the_sops_own_worked_examples(
    counts: tuple[int, int, int],
    compliance: str,
    completeness: str,
    result: str,
    severity: str | None,
) -> None:
    """Appendix A of the SOP. We didn't work these out, so they are a real check."""
    found = verdict(*counts)
    assert found.compliance is not None and found.completeness is not None
    assert (one_decimal(found.compliance), one_decimal(found.completeness)) == (
        compliance,
        completeness,
    )
    assert (found.result, found.severity) == (result, severity)


@pytest.mark.parametrize(
    ("on_time", "late", "result", "severity"),
    [
        (85, 15, "COMPLIANT", None),
        (8499, 1501, "VIOLATION", "MINOR"),  # 84.99%, which rounds to 85.0%
        (75, 25, "VIOLATION", "MINOR"),
        (7499, 2501, "VIOLATION", "MAJOR"),
        (60, 40, "VIOLATION", "MAJOR"),
        (5999, 4001, "VIOLATION", "CRITICAL"),
        (0, 100, "VIOLATION", "CRITICAL"),
        (29, 0, "INSUFFICIENT_DATA", None),
        (30, 0, "COMPLIANT", None),
        (0, 0, "INSUFFICIENT_DATA", None),
    ],
)
def test_the_limits_are_exact(on_time: int, late: int, result: str, severity: str | None) -> None:
    found = verdict(on_time, late)
    assert (found.result, found.severity) == (result, severity)


def test_incomplete_data_is_never_compliant_but_can_be_a_sure_violation() -> None:
    assert verdict(90, 0, 10).result == "COMPLIANT"  # exactly 90% complete
    assert verdict(89, 0, 11).result == "INDETERMINATE"
    # 80 counted and 20 unusable. At best 65 + 20 of 100, which reaches the limit, or 64 + 20.
    assert verdict(65, 15, 20).result == "INDETERMINATE"
    sure = verdict(64, 16, 20)
    assert (sure.result, sure.severity) == ("VIOLATION", "MINOR")
    assert sure.could_change is False


# --- What could change the result --------------------------------------------------------


def smallest_change(on_time: int, late: int, unusable: int, limit: Fraction) -> int | None:
    """Try every combination: each unusable record was on time, late, or shouldn't count."""

    def met(good: int, bad: int) -> bool:
        return Fraction(100 * good, good + bad) >= limit

    before = met(on_time, late)
    changes = [
        case.count("on time") + case.count("late")
        for case in itertools.product(("on time", "late", "not counted"), repeat=unusable)
        if met(on_time + case.count("on time"), late + case.count("late")) != before
    ]
    return min(changes, default=None)


@pytest.mark.parametrize("limit", [Fraction(85), Fraction(90), Fraction(133, 2)])
def test_the_number_needed_matches_trying_every_combination(limit: Fraction) -> None:
    unusable = 5
    for counted in range(1, 41):
        for on_time in range(counted + 1):
            tried = smallest_change(on_time, counted - on_time, unusable, limit)
            needed = needed_to_change(on_time, counted, limit)
            assert needed >= 1
            assert tried == (needed if needed <= unusable else None), (on_time, counted)


def test_the_example_in_the_plan() -> None:
    found = verdict(99, 16, 5)
    assert found.result == "COMPLIANT" and found.needed_to_change == 2 and found.could_change
    assert found.worst_case == Fraction(165, 2)  # 82.5%
    assert found.best_case is not None and one_decimal(found.best_case) == "86.7"


def test_records_with_no_department_are_kept_apart() -> None:
    found = verdict(99, 16, unusable=1, unassigned=1)
    assert found.could_change is False
    assert found.could_change_with_unassigned is True


# --- Policy versions ---------------------------------------------------------------------


def results(versions: list[Policy], rows: list[dict[str, str]]) -> dict[int, tuple[str, str]]:
    return {
        v.month.month: (v.policy.version, v.result)
        for v in check(rows, versions).verdicts
        if v.department == "ORTH"
    }


def test_a_new_version_changes_only_the_months_from_its_start() -> None:
    rows = [row for month in (7, 8, 9) for row in many(87, 13, month=month)]
    assert results([POLICY], rows) == {m: ("3.0", "COMPLIANT") for m in (7, 8, 9)}
    stricter = Policy(rules_with("4.0", "2026-09-01", 90.0))
    assert results([POLICY, stricter], rows) == {
        7: ("3.0", "COMPLIANT"),
        8: ("3.0", "COMPLIANT"),
        9: ("4.0", "VIOLATION"),
    }


def test_the_sorting_also_follows_the_version_of_the_month() -> None:
    document = rules_with("4.0", "2026-09-01")
    for department in document["departments"]:
        department["targets"]["scheduled_minutes"] = 10  # everyone waited 20 minutes
    rows = [row for month in (8, 9) for row in many(40, 0, month=month)]
    assert results([POLICY, Policy(document)], rows) == {
        8: ("3.0", "COMPLIANT"),
        9: ("4.0", "VIOLATION"),
    }


# --- Nothing disappears --------------------------------------------------------------------


def test_every_row_is_in_exactly_one_place() -> None:
    rows = [*many(3, 2, 1), raw(department="OPD-2"), in_month(8)]
    outcome = check(rows, [POLICY])
    assert len(outcome.records) == len(rows)
    assert sum(v.total for v in outcome.verdicts) == len(rows) - 1
    june = next(v for v in outcome.verdicts if (v.department, v.month) == ("ORTH", JUNE))
    assert (june.counted, june.unusable, june.unassigned) == (5, 1, 1)
    # July has no rows at all. It is shown, not skipped.
    assert {v.month.month for v in outcome.verdicts} == {6, 7, 8}


def test_versions_that_disagree_on_a_records_month_stop_the_check() -> None:
    # The new version reads the kiosk's dates month first, so this row moves from July to June.
    document = rules_with("4.0", "2026-07-01")
    for source in document["data_sources"]:
        if source["code"] == "KIOSK":
            source["strptime"] = "%m/%d/%Y %H:%M"
    time = "06/07/2026 14:05"
    row = raw(data_source="KIOSK", appointment_timestamp=time, registration_timestamp=time)
    with pytest.raises(PolicyError, match="disagree on which month"):
        check([row, *many(1, 0), *many(1, 0, month=7)], [POLICY, Policy(document)])


@pytest.mark.parametrize(
    ("value", "shown"),
    [(Fraction(8495, 100), "85.0"), (Fraction(8494, 100), "84.9"), (Fraction(100), "100.0")],
)
def test_rounding_is_half_up(value: Fraction, shown: str) -> None:
    assert one_decimal(value) == shown


def test_the_engine_loads_no_model_code() -> None:
    code = (
        "import sys, hospitalops.compliance.__main__\n"
        "bad = [m for m in sys.modules if m.split('.')[0] in ('openai', 'langchain_openai', "
        "'langgraph', 'fastembed') or m.startswith('hospitalops.graph')]\n"
        "sys.exit(f'loaded {bad}' if bad else 0)"
    )
    done = subprocess.run(  # noqa: S603 - our own fixed code
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
