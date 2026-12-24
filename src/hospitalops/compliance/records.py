"""Sort every record into exactly one group: counted, excluded, unusable or duplicate.

Rows arrive as plain text. Nothing is guessed or filled in, and no row is dropped.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from hospitalops.compliance.policy import Facts, Policy, clean_name, holds

type RawRecord = dict[str, str]
Group = Literal["counted", "excluded", "unusable", "duplicate"]
GROUPS: dict[str, Group] = {"EXCLUDED": "excluded", "INVALID": "unusable"}

TIMES = {
    "appt_ts": "appointment_timestamp",
    "reg_ts": "registration_timestamp",
    "start_ts": "consultation_start_timestamp",
    "end_ts": "consultation_end_timestamp",
    "created_ts": "record_creation_timestamp",
}


@dataclass(frozen=True)
class SortedRecord:
    record_id: str
    department: str | None  # None when the entry matches no department in the SOP
    month: date
    group: Group
    outcome: str  # the policy's own name for it, such as INV_MISSING_START
    rule_id: str | None  # the rule that decided it; None for a counted record
    duplicate_of: str | None = None
    booking_class: str | None = None
    waiting_minutes: int | None = None
    target_minutes: int | None = None
    on_time: bool | None = None  # only for counted records


# --- Cleaning --------------------------------------------------------------------------


def read_time(text: str, time_format: str | None) -> datetime | None:
    """A time in its source's own format, cut to the minute (WTM-06).

    A blank, or a value that doesn't fit the format, is missing. It is never guessed.
    """
    if not text.strip() or time_format is None:
        return None
    try:
        return datetime.strptime(text.strip(), time_format).replace(second=0, microsecond=0)
    except ValueError:
        return None


def clean(raw: RawRecord, policy: Policy) -> Facts:
    """Rules NRM-01 to NRM-04, and the waiting time."""
    time_format = policy.time_formats.get(raw["data_source"].strip())
    facts: Facts = {name: read_time(raw[column], time_format) for name, column in TIMES.items()}
    digits = re.sub(r"\D", "", raw["patient_id"])
    visit_types = {v.casefold(): v for v in policy.rules["NRM-03"]["definition"]["allowed"]}
    first_time = next(
        (facts[f] for f in policy.rules["NRM-04"]["definition"]["fields"] if facts[f]), None
    )
    facts |= {
        "record_id": raw["record_id"],
        "dept_code": policy.department_codes.get(clean_name(raw["department"])),
        "patient_key": digits if len(digits) == 6 else None,
        "appointment_key": re.sub(r"[^A-Z0-9]", "", raw["appointment_id"].upper()) or None,
        "visit_norm": visit_types.get(raw["visit_type"].strip().casefold()),
        "status_norm": policy.statuses.get(raw["consultation_status"].strip().casefold()),
        "service_month": first_time.date().replace(day=1) if first_time else None,
    }
    return facts | wait(facts, policy)


def minutes(first: datetime, second: datetime) -> int:
    return int((second - first).total_seconds() // 60)


def wait(facts: Facts, policy: Policy) -> Facts:
    """Rules WTM-01 to WTM-07: when waiting began, how long it lasted, and the target."""
    if facts["appt_ts"] is not None:  # WTM-07: an appointment time outweighs "Walk-in"
        late = holds(policy.rules["WTM-03"]["definition"]["when"], facts)
        booking: str | None = "LATE_ARRIVAL" if late else "SCHEDULED"
    else:
        booking = "WALK_IN" if facts["visit_norm"] == "Walk-in" else None
    waiting: int | None = None
    target: int | None = None
    if booking and facts["reg_ts"] and facts["start_ts"]:
        scheduled = booking == "SCHEDULED"
        began = max(facts["appt_ts"], facts["reg_ts"]) if scheduled else facts["reg_ts"]
        waiting = max(0, minutes(began, facts["start_ts"]))  # WTM-05: seen early is zero
    if booking and facts["dept_code"]:
        kind = "scheduled_minutes" if booking == "SCHEDULED" else "walk_in_minutes"
        target = policy.targets[facts["dept_code"]][kind]
    return {"booking_class": booking, "waiting_minutes": waiting, "target_minutes": target}


# --- Duplicates ------------------------------------------------------------------------


@dataclass(frozen=True)
class DuplicateResult:
    outcome: str
    rule_id: str
    duplicate_of: str | None = None


def find_duplicates(records: Sequence[Facts], policy: Policy) -> dict[str, DuplicateResult]:
    """Rules DED-01 to DED-05. Records that are not in the answer are not affected."""
    found: dict[str, DuplicateResult] = {}
    by_appointment: dict[str, list[Facts]] = defaultdict(list)
    for facts in records:
        if facts["appointment_key"]:
            by_appointment[facts["appointment_key"]].append(facts)
    links: list[list[Facts]] = []
    for same in by_appointment.values():
        if len(same) < 2:
            continue
        patients = {facts["patient_key"] for facts in same}
        if len(patients) == 1 and None not in patients:
            links.append(same)
        else:  # DED-05: one appointment, different or unknown patients. None can be trusted.
            for facts in same:
                found[facts["record_id"]] = DuplicateResult("INV_ID_CONFLICT", "DED-05")
    links += same_visit([f for f in records if f["record_id"] not in found], policy)

    for duplicates in merge(links):
        kept = min(duplicates, key=keep_first)  # DED-03
        for facts in duplicates:
            if facts is not kept:
                shared = facts["appointment_key"] == kept["appointment_key"]
                rule = "DED-01" if shared else "DED-02"
                found[facts["record_id"]] = DuplicateResult("DUPLICATE", rule, kept["record_id"])
        starts = [facts["start_ts"] for facts in duplicates if facts["start_ts"]]
        allowed = policy.rules["DED-04"]["definition"]["max_start_difference_minutes"]
        if starts and minutes(min(starts), max(starts)) > allowed:
            found[kept["record_id"]] = DuplicateResult("INV_CONFLICTING_DUPLICATE", "DED-04")
    return found


def same_visit(records: Iterable[Facts], policy: Policy) -> list[list[Facts]]:
    """DED-02: the same patient, department and day, registered close together."""
    definition = policy.rules["DED-02"]["definition"]
    visits: dict[tuple[str, str, date], list[Facts]] = defaultdict(list)
    for facts in records:
        if (
            all(facts[name] is not None for name in definition["requires_non_null"])
            and facts["status_norm"] not in definition["ignore_status"]
            and facts["visit_norm"] not in definition["ignore_visit_types"]
        ):
            key = (facts["patient_key"], facts["dept_code"], facts["reg_ts"].date())
            visits[key].append(facts)
    sets: list[list[Facts]] = []
    for visit in visits.values():
        visit.sort(key=lambda facts: (facts["reg_ts"], facts["record_id"]))
        current: list[Facts] = []
        for facts in visit:
            gap = minutes(current[0]["reg_ts"], facts["reg_ts"]) if current else 0
            if gap > definition["max_gap_minutes"]:
                sets.append(current)
                current = []
            current.append(facts)
        sets.append(current)
    return [found for found in sets if len(found) > 1]


def merge(links: Iterable[list[Facts]]) -> list[list[Facts]]:
    """Join sets that share a record, so that each record ends up in one set."""
    joined: list[dict[str, Facts]] = []
    for link in links:
        new = {facts["record_id"]: facts for facts in link}
        apart = []
        for existing in joined:
            if existing.keys() & new.keys():
                new |= existing
            else:
                apart.append(existing)
        joined = [*apart, new]
    return [list(found.values()) for found in joined]


def keep_first(facts: Facts) -> tuple[int, datetime, str]:
    """DED-03: most of the three times, then created first, then the lowest number."""
    times = sum(facts[name] is not None for name in ("reg_ts", "start_ts", "end_ts"))
    return (-times, facts["created_ts"] or datetime.max, facts["record_id"])


# --- Sorting ---------------------------------------------------------------------------


def sort_records(rows: Sequence[RawRecord], policy: Policy) -> list[SortedRecord]:
    """One answer for every row received, in the same order."""
    records = [clean(row, policy) for row in rows]
    if len({facts["record_id"] for facts in records}) != len(records):
        raise ValueError("two rows have the same record_id")
    undated = [facts["record_id"] for facts in records if facts["service_month"] is None]
    if undated:
        raise ValueError(f"no month can be worked out for {', '.join(undated[:5])}")
    duplicates = find_duplicates(records, policy)
    return [sort_one(facts, duplicates.get(facts["record_id"]), policy) for facts in records]


def sort_one(facts: Facts, duplicate: DuplicateResult | None, policy: Policy) -> SortedRecord:
    group: Group = "counted"
    outcome, rule_id, duplicate_of = "ELIGIBLE", None, None
    if duplicate:
        group = "duplicate" if duplicate.duplicate_of else "unusable"
        outcome, rule_id = duplicate.outcome, duplicate.rule_id
        duplicate_of = duplicate.duplicate_of
    else:
        for rule in policy.sorting_rules:
            if holds(rule["evaluation"]["when"], facts):
                group = GROUPS[rule["evaluation"]["outcome_group"]]
                outcome, rule_id = rule["evaluation"]["outcome"], rule["rule_id"]
                break
    waiting, target = facts["waiting_minutes"], facts["target_minutes"]
    if group == "counted" and (waiting is None or target is None):
        # The sorting rules should make this impossible. A new version might not.
        raise ValueError(f"{facts['record_id']} would be counted without a waiting time")
    return SortedRecord(
        record_id=facts["record_id"],
        department=facts["dept_code"],
        month=facts["service_month"],
        group=group,
        outcome=outcome,
        rule_id=rule_id,
        duplicate_of=duplicate_of,
        booking_class=facts["booking_class"],
        waiting_minutes=waiting,
        target_minutes=target,
        on_time=waiting <= target if group == "counted" else None,
    )
