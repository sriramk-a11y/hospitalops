"""Our figures for the real files against the monthly summary that came with them.

The summary was opened only after the engine's first run. The system never loads it.
"""

import csv
from pathlib import Path

from hospitalops.compliance.__main__ import RECORDS
from hospitalops.compliance.engine import check, one_decimal
from tests.compliance_data import POLICY

SUMMARY = Path(__file__).parents[1] / "expected" / "Department_Monthly_Summary.csv"


def test_every_department_and_month_matches_the_summary() -> None:
    with RECORDS.open(encoding="utf-8", newline="") as handle:
        found = check(list(csv.DictReader(handle)), [POLICY])
    ours = {}
    for v in found.verdicts:
        assert v.compliance is not None and v.completeness is not None
        ours[f"{v.month:%Y-%m}", v.department] = {
            "total_registrations": str(v.total),
            "duplicate_records": str(v.duplicates),
            "excluded_consultations": str(v.excluded),
            "invalid_records": str(v.unusable),
            "eligible_consultations": str(v.counted),
            "consultations_within_target": str(v.on_time),
            "compliance_percentage": one_decimal(v.compliance),
            "data_completeness_percentage": one_decimal(v.completeness),
            "compliance_result": v.result,
            "severity": v.severity or "",
        }
    with SUMMARY.open(encoding="utf-8", newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if r["department_code"] != "UNASSIGNED"]
    assert len(rows) == len(ours) == 30
    for row in rows:
        mine = ours[row["month"], row["department_code"]]
        assert mine == {name: row[name] for name in mine}
