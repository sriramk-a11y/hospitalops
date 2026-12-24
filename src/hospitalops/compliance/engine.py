"""Judge the waiting-time target (KPI-01) for each department and month.

The SOP's result is reported exactly as the SOP defines it. Beside it stands our own check: how
many unusable records it would take to change that result. That check is about missing
information. It is not a probability, and it says nothing about chance.
"""

import hashlib
import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Literal

from hospitalops.compliance.policy import (
    TARGET_RULE,
    Policy,
    PolicyError,
    exact,
    next_month,
    version_for,
)
from hospitalops.compliance.records import RawRecord, SortedRecord, sort_records

Result = Literal["COMPLIANT", "VIOLATION", "INDETERMINATE", "INSUFFICIENT_DATA"]


def engine_version() -> str:
    """A fingerprint of the code that decides results, so that it can't be forgotten."""
    digest = hashlib.sha256()
    for name in ("policy.py", "records.py", "engine.py"):
        digest.update((Path(__file__).parent / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]


def percent(part: int, whole: int) -> Fraction | None:
    return Fraction(100 * part, whole) if whole else None


def one_decimal(value: Fraction) -> str:
    """NRM-05: rounded half up, for showing only. Limits are compared before rounding."""
    tenths = math.floor(value * 10 + Fraction(1, 2))
    return f"{tenths // 10}.{tenths % 10}"


@dataclass(frozen=True)
class Verdict:
    policy: Policy
    department: str
    month: date
    result: Result
    severity: str | None
    counted: int
    on_time: int
    excluded: int
    unusable: int
    duplicates: int
    # Unusable records of this month that belong to no known department, so perhaps to this one.
    unassigned: int
    # The fewest records that would change the result, if they had been late (or on time) and
    # the other unusable ones didn't count at all. None when the SOP gives no result to change.
    needed_to_change: int | None

    @property
    def rule_id(self) -> str:
        return TARGET_RULE

    @property
    def threshold(self) -> Fraction:
        return exact(self.policy.target["threshold"])

    @property
    def total(self) -> int:
        return self.counted + self.excluded + self.unusable + self.duplicates

    @property
    def compliance(self) -> Fraction | None:
        return percent(self.on_time, self.counted)

    @property
    def completeness(self) -> Fraction | None:
        return percent(self.counted, self.counted + self.unusable)

    @property
    def worst_case(self) -> Fraction | None:
        """Compliance if every unusable record had been late."""
        return percent(self.on_time, self.counted + self.unusable)

    @property
    def best_case(self) -> Fraction | None:
        """Compliance if every unusable record had been on time."""
        return percent(self.on_time + self.unusable, self.counted + self.unusable)

    @property
    def could_change(self) -> bool | None:
        """Whether this department's own unusable records are enough to change the result."""
        if self.needed_to_change is None:
            return None
        return self.needed_to_change <= self.unusable

    @property
    def could_change_with_unassigned(self) -> bool | None:
        if self.needed_to_change is None:
            return None
        return self.needed_to_change <= self.unusable + self.unassigned


def needed_to_change(on_time: int, counted: int, threshold: Fraction) -> int:
    """The fewest extra records that would move the rate to the other side of the limit."""
    share = threshold / 100
    if on_time >= share * counted:
        # Late records make the rate on_time / (counted + n). Find the first n below the limit.
        return math.floor(on_time / share) - counted + 1
    if share == 1:
        raise PolicyError("a 100% target that was missed can never be met")
    # On-time records make it (on_time + n) / (counted + n). Find the first n that reaches it.
    return math.ceil((share * counted - on_time) / (1 - share))


def judge(
    policy: Policy, department: str, month: date, records: Sequence[SortedRecord], unassigned: int
) -> Verdict:
    """Clauses 7.6.1, 8.1, 8.5 and 8.6. `records` are this department's, for this month."""
    groups = Counter(record.group for record in records)
    counted, unusable = groups["counted"], groups["unusable"]
    on_time = sum(record.on_time is True for record in records)
    target, gate = policy.target, policy.target["completeness_gate"]
    threshold = exact(target["threshold"])
    compliance = percent(on_time, counted)
    result: Result
    if compliance is None or counted < target["minimum_denominator"]:
        result = "INSUFFICIENT_DATA"
    elif Fraction(100 * counted, counted + unusable) < exact(gate["minimum"]):
        best = Fraction(100 * (on_time + unusable), counted + unusable)
        result = "VIOLATION" if best < threshold else "INDETERMINATE"
    else:
        result = "COMPLIANT" if compliance >= threshold else "VIOLATION"
    settled, missed = result in ("COMPLIANT", "VIOLATION"), result == "VIOLATION"
    return Verdict(
        policy=policy,
        department=department,
        month=month,
        result=result,
        severity=policy.severity(compliance) if missed and compliance is not None else None,
        counted=counted,
        on_time=on_time,
        excluded=groups["excluded"],
        unusable=unusable,
        duplicates=groups["duplicate"],
        unassigned=unassigned,
        needed_to_change=needed_to_change(on_time, counted, threshold) if settled else None,
    )


@dataclass(frozen=True)
class Check:
    """Everything one run worked out: a place for every record, and the verdicts."""

    records: list[tuple[Policy, SortedRecord]]
    verdicts: list[Verdict]

    @property
    def policies(self) -> list[Policy]:
        used = {verdict.policy.fingerprint: verdict.policy for verdict in self.verdicts}
        return sorted(used.values(), key=lambda policy: policy.effective_from)


def check(rows: Sequence[RawRecord], versions: Sequence[Policy]) -> Check:
    """Judge every department and month in the data, each by the version in force then."""
    if not rows:
        raise ValueError("there are no records to check")
    sorted_by = {policy.fingerprint: sort_records(rows, policy) for policy in versions}
    months = {record.month for records in sorted_by.values() for record in records}
    placed: list[tuple[Policy, SortedRecord]] = []
    verdicts: list[Verdict] = []
    month, last = min(months), max(months)
    while month <= last:
        policy = version_for(month, versions)
        here = [r for r in sorted_by[policy.fingerprint] if r.month == month]
        placed += [(policy, record) for record in here]
        unassigned = sum(r.department is None and r.group == "unusable" for r in here)
        for code in policy.departments:
            own = [r for r in here if r.department == code]
            verdicts.append(judge(policy, code, month, own, unassigned))
        month = next_month(month)
    reconcile(rows, placed, verdicts)
    return Check(placed, verdicts)


def reconcile(
    rows: Sequence[RawRecord],
    placed: Sequence[tuple[Policy, SortedRecord]],
    verdicts: Sequence[Verdict],
) -> None:
    """REC-01: every row received is in exactly one place, or there are no results at all."""
    if sorted(r.record_id for _, r in placed) != sorted(row["record_id"] for row in rows):
        raise PolicyError("the policy versions disagree on which month some records belong to")
    without_department = sum(record.department is None for _, record in placed)
    if sum(verdict.total for verdict in verdicts) + without_department != len(rows):
        raise PolicyError("the counts don't add up to the number of rows received")
