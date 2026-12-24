"""Which SOP version applies, and refusing rules the code can't carry out."""

from datetime import date
from typing import Any

import pytest

from hospitalops.compliance.policy import Policy, PolicyError, fingerprint, version_for
from tests.compliance_data import POLICY, V3, rule, rules_with

JUNE, SEPTEMBER = date(2026, 6, 1), date(2026, 9, 1)


def test_each_month_uses_the_version_in_force_then() -> None:
    newer = Policy(rules_with("4.0", "2026-09-01", 90.0))
    for versions in ([POLICY, newer], [newer, POLICY]):
        assert version_for(date(2026, 8, 1), versions) is POLICY
        assert version_for(SEPTEMBER, versions) is newer
        assert version_for(date(2026, 12, 1), versions) is newer


def test_a_month_before_the_first_version_has_no_answer() -> None:
    with pytest.raises(PolicyError, match="no policy version was in force in March 2026"):
        version_for(date(2026, 3, 1), [POLICY])


def test_a_version_that_starts_mid_month_is_refused_for_that_month_only() -> None:
    newer = Policy(rules_with("4.0", "2026-09-15"))
    with pytest.raises(PolicyError, match="part way through September 2026"):
        version_for(SEPTEMBER, [POLICY, newer])
    assert version_for(date(2026, 8, 1), [POLICY, newer]) is POLICY
    assert version_for(date(2026, 10, 1), [POLICY, newer]) is newer


def test_two_versions_cannot_start_on_the_same_day() -> None:
    with pytest.raises(PolicyError, match="same day"):
        version_for(JUNE, [POLICY, Policy(rules_with("4.0"))])


def test_the_fingerprint_ignores_key_order_but_not_words() -> None:
    assert fingerprint(dict(reversed(V3.items()))) == POLICY.fingerprint
    changed = rules_with()
    rule(changed, "KPI-01")["source_refs"][0]["source_text"] += " "
    assert fingerprint(changed) != POLICY.fingerprint


def new_method(document: Any) -> None:
    rule(document, "NRM-02")["definition"]["outputs"]["patient_key"]["method"] = "FULL_TEXT"


def new_setting(document: Any) -> None:
    rule(document, "KPI-01")["evaluation"]["weighting"] = "by consultant"


def new_operator(document: Any) -> None:
    rule(document, "CLS-15")["evaluation"]["when"]["op"] = "about"


def new_field(document: Any) -> None:
    rule(document, "CLS-15")["evaluation"]["when"]["left"] = {"field": "mood"}


def new_duplicate_rule(document: Any) -> None:
    document["rules"].append(rule(document, "DED-05") | {"rule_id": "DED-06"})


def rule_switched_off(document: Any) -> None:
    rule(document, "WTM-03")["execution_status"] = "HUMAN_INTERPRETATION_REQUIRED"


def same_order(document: Any) -> None:
    rule(document, "CLS-15")["evaluation"]["order"] = 1


def completeness_disagrees(document: Any) -> None:
    rule(document, "KPI-04")["evaluation"]["threshold"] = 95.0


@pytest.mark.parametrize(
    "change",
    [
        new_method,
        new_setting,
        new_operator,
        new_field,
        new_duplicate_rule,
        rule_switched_off,
        same_order,
        completeness_disagrees,
    ],
)
def test_rules_the_code_cannot_carry_out_are_refused(change: Any) -> None:
    document = rules_with()
    change(document)
    with pytest.raises(PolicyError):
        Policy(document)


def test_the_first_verdict_needs_35_rules() -> None:
    supporting = {"NORMALISATION", "DEDUPLICATION", "RECORD_CLASSIFICATION", "WAIT_CALCULATION"}
    used = [r for r in V3["rules"] if r["rule_type"] in supporting | {"RECONCILIATION"}]
    assert len(used) + len(["KPI-01", "KPI-04"]) == 35
