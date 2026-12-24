"""The real rules file, a made-up second SOP version, and small records for tests.

The second version exists only here. The hospital's files hold version 3.0 alone.
"""

import copy
import itertools
import json
from datetime import date
from typing import Any

from hospitalops.compliance.__main__ import RULES
from hospitalops.compliance.policy import Policy
from hospitalops.compliance.records import Group, RawRecord, SortedRecord

V3: dict[str, Any] = json.loads(RULES.read_text(encoding="utf-8"))
_numbers = itertools.count(1)


def rules_with(version: str = "3.0", start: str = "2026-04-01", limit: float = 85.0) -> Any:
    """A copy of the rules that tests can change."""
    document = copy.deepcopy(V3)
    document["policy"] |= {"version": version, "effective_date": start}
    rule(document, "KPI-01")["evaluation"]["threshold"] = limit
    if limit != 85.0:
        bands = rule(document, "KPI-01")["severity_bands"]
        bands[0]["max_exclusive"] = limit
    return document


def rule(document: Any, rule_id: str) -> Any:
    return next(r for r in document["rules"] if r["rule_id"] == rule_id)


def raw(**changes: str) -> RawRecord:
    """A booked Orthopaedics patient, seen 20 minutes after a 10:00 appointment."""
    number = next(_numbers)
    row = {
        "record_id": f"R{number:06}",
        "patient_id": f"NMH-P-{100000 + number}",
        "appointment_id": f"APT-2606-{number:06}",
        "department": "Orthopaedics",
        "registration_timestamp": "2026-06-10 09:50:00",
        "appointment_timestamp": "2026-06-10 10:00:00",
        "consultation_start_timestamp": "2026-06-10 10:20:00",
        "consultation_end_timestamp": "2026-06-10 10:35:00",
        "patient_category": "General",
        "visit_type": "New Appointment",
        "consultation_status": "Completed",
        "delay_reason": "",
        "consultant_code": "OR-01",
        "data_source": "HIS_CORE",
        "record_creation_timestamp": "2026-06-10 09:50:00",
    }
    assert changes.keys() <= row.keys()
    return row | changes


def in_month(month: int, **changes: str) -> RawRecord:
    row = raw(**changes)
    return {name: value.replace("2026-06-", f"2026-{month:02}-") for name, value in row.items()}


def many(on_time: int, late: int, unusable: int = 0, month: int = 6) -> list[RawRecord]:
    """Orthopaedics records for one month: the limit for a booked patient is 30 minutes."""
    return (
        [in_month(month) for _ in range(on_time)]
        + [in_month(month, consultation_start_timestamp="2026-06-10 10:31:00") for _ in range(late)]
        + [in_month(month, consultation_start_timestamp="") for _ in range(unusable)]
    )


def placed(on_time: int, late: int, unusable: int = 0, **others: int) -> list[SortedRecord]:
    """Records that are already sorted, for testing the judging alone."""

    def make(group: Group, on_time: bool | None = None) -> SortedRecord:
        return SortedRecord("R", "ORTH", date(2026, 6, 1), group, "-", None, on_time=on_time)

    return (
        [make("counted", True)] * on_time
        + [make("counted", False)] * late
        + [make("unusable")] * unusable
        + [make("excluded")] * others.get("excluded", 0)
        + [make("duplicate")] * others.get("duplicates", 0)
    )


POLICY = Policy(V3)
