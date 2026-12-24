"""Command line for the compliance engine. It uses no AI.

python -m hospitalops.compliance check
python -m hospitalops.compliance show ORTH 2026-06
"""

import argparse
import json
from datetime import date
from pathlib import Path

from hospitalops.compliance import store
from hospitalops.compliance.engine import one_decimal, percent
from hospitalops.compliance.policy import TARGET_RULE, PolicyError
from hospitalops.compliance.store import Conn, SavedVerdict
from hospitalops.config import get_settings

DATA = Path(__file__).resolve().parents[3] / "data" / "opd"
RULES = DATA / "Hospital_OPD_Policy_Rules.json"
RECORDS = DATA / "Patient_Registration_Consultation_Data.csv"

RESULTS = {
    "COMPLIANT": "Compliant",
    "VIOLATION": "Violation",
    "INDETERMINATE": "Indeterminate",
    "INSUFFICIENT_DATA": "Too few records",
}


def rate(part: int, whole: int) -> str:
    value = percent(part, whole)
    return "no records" if value is None else f"{one_decimal(value)}%"


def records(number: int) -> str:
    return "1 record" if number == 1 else f"{number} records"


def what_could_change(verdict: SavedVerdict) -> list[str]:
    """The missing information in plain words. Never a probability."""
    lines = []
    whole = verdict.counted + verdict.unusable
    needed = verdict.needed_to_change
    if verdict.unusable:
        low = rate(verdict.on_time, whole)
        high = rate(verdict.on_time + verdict.unusable, whole)
        verb = "is" if verdict.unusable == 1 else "are"
        lines.append(
            f"{records(verdict.unusable)} {verb} unusable. If all had been late the rate would "
            f"be {low}; if all had been on time, {high}."
        )
    else:
        lines.append("No record of this department is unusable.")
    if needed is None:
        lines.append("The SOP gives no result here that they could change.")
    else:
        side = "late" if verdict.result == "COMPLIANT" else "on time"
        if needed <= verdict.unusable:
            lines.append(f"They could change this result: {needed} of them, if {side}, is enough.")
        else:
            lines.append(f"They can't change this result: it would take {needed} that were {side}.")
        if verdict.unusable < needed <= verdict.unusable + verdict.unassigned:
            lines.append("Together with the records below, they could.")
    if verdict.unassigned:
        lines.append(
            f"{records(verdict.unassigned)} this month had no recognisable department and could "
            "belong to any of them."
        )
    lines.append(
        "This assumes the counted records are right. Visits that were never recorded can't be seen."
    )
    return lines


def show(conn: Conn, department: str, month: date) -> str:
    saved = store.history(conn, TARGET_RULE, department, month)
    if not saved:
        return f"There is no saved result for {department} in {month:%B %Y}."
    verdict, earlier = saved[0], saved[1:]
    policy = store.policy_by_fingerprint(conn, verdict.policy)
    rule = policy.rules[TARGET_RULE]
    threshold = policy.target["threshold"]
    severity = f" ({verdict.severity.lower()})" if verdict.severity else ""
    lines = [
        f"{policy.departments[department]}, {month:%B %Y}: {rule['name']}",
        f"RESULT  {RESULTS[verdict.result]}{severity}",
        "",
        f"THE RULE  {policy.label}, in force from {policy.effective_from:%-d %B %Y}",
    ]
    lines += [
        f"  {s['clause']} (page {s['page']}): {s['source_text']}" for s in rule["source_refs"]
    ]
    lines += [
        "",
        "THE CALCULATION",
        f"  {verdict.on_time} on time / {verdict.counted} counted = "
        f"{rate(verdict.on_time, verdict.counted)}, and the limit is {threshold}% or above",
        f"  {verdict.counted} usable / {verdict.counted + verdict.unusable} that should count = "
        f"{rate(verdict.counted, verdict.counted + verdict.unusable)} complete, "
        f"and the SOP needs {policy.target['completeness_gate']['minimum']}%",
        "",
        "LEFT OUT",
    ]
    for row in store.left_out(conn, verdict.run_id, department, month):
        rule = policy.rules[row["rule_id"]]
        clauses = ", ".join(source["clause"] for source in rule["source_refs"])
        lines.append(
            f"  {row['record_group']:<10}{row['records']:>4}  {rule['name']} (SOP {clauses})"
        )
    lines += ["", "COULD THE UNUSABLE RECORDS CHANGE THIS?"]
    lines += [f"  {line}" for line in what_could_change(verdict)]
    lines += [
        "",
        f"HOW IT WAS PRODUCED  check {verdict.run_id} on {verdict.ran_at:%-d %B %Y %H:%M %Z}, "
        f"policy {verdict.version} revision {verdict.revision}, data {verdict.extract[:12]}, "
        f"code {verdict.engine_version}",
    ]
    newer = verdict
    for older in earlier:
        reasons = " and ".join(store.what_differs(newer, older)) or "a check of other months"
        lines.append(
            f"  Earlier: check {older.run_id} said {RESULTS[older.result]}, "
            f"{rate(older.on_time, older.counted)}. The next check used {reasons}."
        )
        newer = older
    return "\n".join(lines)


def overview(conn: Conn, run_id: int) -> str:
    lines = [f"{'':<6}{'Month':<9}{'On time':>8}  {'Limit':>5}  {'Unusable':>8}  Result"]
    for row in store.verdicts_of(conn, run_id):
        result = RESULTS[row["result"]] + (
            f", {row['severity'].lower()}" if row["severity"] else ""
        )
        needed = row["needed_to_change"]
        if needed is not None and needed <= row["unusable"]:
            result += f" (could change with {needed} of the unusable records)"
        lines.append(
            f"{row['department']:<6}{row['month']:%Y-%m}  "
            f"{rate(row['on_time'], row['counted']):>8}  {float(row['threshold']):>4}%  "
            f"{row['unusable']:>8}  {result}"
        )
    return "\n".join(lines)


def month_of(text: str) -> date:
    return date.fromisoformat(f"{text}-01")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hospitalops.compliance")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="Load the files, check every month and save")
    check.add_argument("--rules", type=Path, default=RULES)
    check.add_argument("--records", type=Path, default=RECORDS)
    check.add_argument("--correction", metavar="REASON", help="Why these rules replace a reading")
    detail = commands.add_parser("show", help="One saved verdict, with everything behind it")
    detail.add_argument("department")
    detail.add_argument("month", type=month_of, help="for example 2026-06")
    args = parser.parse_args(argv)

    try:
        with store.connect(get_settings().compliance_database_url) as conn:
            if args.command == "show":
                print(show(conn, args.department.upper(), args.month))
                return 0
            document = json.loads(args.rules.read_text(encoding="utf-8"))
            policy = store.add_policy(conn, document, args.correction)
            extract = store.add_extract(conn, args.records)
            run = store.run_check(conn, policy.policy_id, extract)
            print(overview(conn, run.id))
            state = "saved" if run.is_new else "already saved: the same policy, data and code"
            print(f"\ncheck {run.id} ({state})")
    except (PolicyError, ValueError) as problem:
        print(f"Stopped, and nothing was saved: {problem}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
