"""One version of the SOP as rules, and which version applies to which month.

The rules file decides the numbers. The code decides the methods. If a file asks for a method
this code doesn't have, loading it fails, so a rule is never quietly ignored.
"""

import hashlib
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from functools import cached_property
from typing import Any

type Json = dict[str, Any]
type Facts = dict[str, Any]


class PolicyError(Exception):
    """The rules can't be applied as they stand. The message says why."""


# --- What this code can do -------------------------------------------------------------

# How each cleaning, duplicate and waiting-time rule must be written in the file. NUMBER marks
# a value the file may change, and CONDITION a test it may change. Anything else must match.
NUMBER, CONDITION = "<number>", "<condition>"
METHODS: dict[str, Json] = {
    "NRM-01": {
        "field": "department",
        "output": "dept_code",
        "method": "ALIAS_LOOKUP",
        "table": "departments[].aliases",
        "match": "trim, collapse spaces, ignore case",
        "on_no_match": None,
    },
    "NRM-02": {
        "outputs": {
            "patient_key": {"field": "patient_id", "method": "SIX_DIGIT_NUMBER"},
            "appointment_key": {"field": "appointment_id", "method": "ALPHANUMERIC_UPPER"},
        }
    },
    "NRM-03": {
        "field": "visit_type",
        "output": "visit_norm",
        "method": "CASE_INSENSITIVE",
        "allowed": ["New Appointment", "Follow-up Appointment", "Walk-in", "Emergency"],
        "on_no_match": None,
    },
    "NRM-04": {
        "output": "service_month",
        "method": "FIRST_NON_NULL_MONTH",
        "fields": ["appt_ts", "start_ts", "reg_ts", "created_ts"],
    },
    "NRM-05": {"method": "ROUND_FOR_REPORTING_ONLY", "decimals": 1, "mode": "HALF_UP"},
    "DED-01": {
        "step": 1,
        "group_by": ["appointment_key"],
        "requires": "all patient_key values non-null and equal",
        "outcome": "DUPLICATE_SET",
    },
    "DED-02": {
        "step": 2,
        "group_by": ["patient_key", "dept_code", "date(reg_ts)"],
        "max_gap_minutes": NUMBER,
        "gap_basis": "from the first registration in the set",
        "ignore_status": ["CANCELLED", "NO_SHOW"],
        "ignore_visit_types": ["Emergency"],
        "requires_non_null": ["patient_key", "dept_code", "reg_ts"],
        "outcome": "DUPLICATE_SET",
    },
    "DED-03": {
        "step": 3,
        "retain_order": [
            "most non-null of reg_ts, start_ts, end_ts",
            "earliest created_ts",
            "lowest record_id",
        ],
        "others_outcome": "DUPLICATE",
    },
    "DED-04": {
        "step": 4,
        "max_start_difference_minutes": NUMBER,
        "retained_outcome": "INV_CONFLICTING_DUPLICATE",
    },
    "DED-05": {
        "step": 1,
        "group_by": ["appointment_key"],
        "applies_when": "patient_key values differ or any is null",
        "outcome": "INV_ID_CONFLICT",
    },
    "WTM-01": {
        "booking_class": "SCHEDULED",
        "wait_start": {"max": ["appt_ts", "reg_ts"]},
        "target": "scheduled_minutes",
    },
    "WTM-02": {
        "booking_class": "WALK_IN",
        "wait_start": {"field": "reg_ts"},
        "target": "walk_in_minutes",
    },
    "WTM-03": {
        "booking_class": "LATE_ARRIVAL",
        "when": CONDITION,
        "wait_start": {"field": "reg_ts"},
        "target": "walk_in_minutes",
    },
    "WTM-04": {"wait_end": {"field": "start_ts"}},
    "WTM-05": {"floor_minutes": 0},
    "WTM-06": {"truncate_to": "minute", "within_target_operator": "le"},
    "WTM-07": {
        "when": {"op": "not_null", "left": {"field": "appt_ts"}},
        "treat_as": "SCHEDULED",
    },
}
METHOD_TYPES = {"NORMALISATION", "DEDUPLICATION", "WAIT_CALCULATION"}
TARGET_RULE = "KPI-01"
COMPLETENESS_RULE = "KPI-04"
KPI_SHAPES: dict[str, Json] = {
    TARGET_RULE: {
        "type": "threshold",
        "metric_id": "KPI-01",
        "numerator": ["eligible_within_target"],
        "denominator": ["eligible"],
        "operator": "ge",
        "threshold": NUMBER,
        "unit": "percent",
        "frequency": "MONTHLY",
        "group_by": ["dept_code", "service_month"],
        "minimum_denominator": NUMBER,
        "completeness_gate": {
            "metric_id": "KPI-04",
            "minimum": NUMBER,
            "best_case_formula": "(eligible_within_target + invalid) / (eligible + invalid) * 100",
            "if_best_case_below_threshold": "VIOLATION",
            "otherwise": "INDETERMINATE",
        },
        "insufficient_data_result": "INSUFFICIENT_DATA",
    },
    COMPLETENESS_RULE: {
        "type": "threshold",
        "metric_id": "KPI-04",
        "numerator": ["eligible"],
        "denominator": ["eligible", "invalid"],
        "operator": "ge",
        "threshold": NUMBER,
        "unit": "percent",
        "frequency": "MONTHLY",
        "group_by": ["dept_code", "service_month"],
        "minimum_denominator": NUMBER,
    },
}
FIELDS = {
    *("appt_ts", "reg_ts", "start_ts", "end_ts", "created_ts", "dept_code", "patient_key"),
    *("appointment_key", "visit_norm", "status_norm", "service_month", "waiting_minutes"),
}


def matches(found: Any, expected: Any) -> bool:
    if expected == NUMBER:
        return isinstance(found, int | float) and not isinstance(found, bool)
    if expected == CONDITION:
        check_condition(found)
        return True
    if isinstance(expected, dict):
        return (
            isinstance(found, dict)
            and found.keys() == expected.keys()
            and all(matches(found[key], expected[key]) for key in expected)
        )
    return bool(found == expected)


# --- Conditions ------------------------------------------------------------------------

COMPARE: dict[str, Callable[[Any, Any], bool]] = {
    "eq": lambda a, b: a == b,
    "ne": lambda a, b: a != b,
    "lt": lambda a, b: a < b,
    "le": lambda a, b: a <= b,
    "gt": lambda a, b: a > b,
    "ge": lambda a, b: a >= b,
    "in": lambda a, b: a in b,
}


def check_condition(when: Any) -> None:
    """Refuse a condition that `holds` can't work out."""
    match when:
        case {"all": [*parts], **rest} if parts and not rest:
            for part in parts:
                check_condition(part)
        case {"any": [*parts], **rest} if parts and not rest:
            for part in parts:
                check_condition(part)
        case {"op": "is_null" | "not_null", "left": left, **rest} if not rest:
            check_operand(left)
        case {"op": op, "left": left, "right": right, **rest} if op in COMPARE and not rest:
            check_operand(left)
            check_operand(right)
        case _:
            raise PolicyError(f"this condition is not supported: {when}")


def check_operand(operand: Any) -> None:
    match operand:
        case {"value": _, **rest} if not rest:
            return
        case {"field": name, **rest} if not rest and name in FIELDS:
            return
        case {"date_of": name, **rest} if not rest and name in FIELDS:
            return
        case {"minutes_between": [first, second], **rest} if not rest and {first, second} <= FIELDS:
            return
    raise PolicyError(f"this value is not supported: {operand}")


def value_of(operand: Json, facts: Facts) -> Any:
    match operand:
        case {"value": value}:
            return value
        case {"field": name}:
            return facts[name]
        case {"date_of": name}:
            return facts[name] and facts[name].date()
        case {"minutes_between": [first, second]}:
            if facts[first] is None or facts[second] is None:
                return None
            return (facts[second] - facts[first]).total_seconds() / 60
    raise PolicyError(f"this value is not supported: {operand}")


def holds(when: Json, facts: Facts) -> bool:
    """Whether a condition is true. As the rules file says, comparing a missing value is false."""
    if "all" in when:
        return all(holds(part, facts) for part in when["all"])
    if "any" in when:
        return any(holds(part, facts) for part in when["any"])
    left = value_of(when["left"], facts)
    if when["op"] == "is_null":
        return left is None
    if when["op"] == "not_null":
        return left is not None
    right = value_of(when["right"], facts)
    return left is not None and right is not None and COMPARE[when["op"]](left, right)


# --- A version of the policy -----------------------------------------------------------


def fingerprint(document: Json) -> str:
    """The same for the same rules, whatever the order of keys or the spacing."""
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def clean_name(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


@dataclass(frozen=True)
class Policy:
    document: Json

    def __post_init__(self) -> None:
        known = METHODS | KPI_SHAPES
        for rule_id, shape in known.items():
            rule = self.rules.get(rule_id)
            if rule is None or rule["execution_status"] != "EXECUTABLE":
                raise PolicyError(f"{self.label} has no rule {rule_id} that can run")
            if not matches(rule.get("definition") or rule.get("evaluation"), shape):
                raise PolicyError(f"{self.label}: {rule_id} asks for something the code can't do")
        for rule_id, rule in self.rules.items():
            if rule["rule_type"] in METHOD_TYPES and rule_id not in METHODS:
                raise PolicyError(f"{self.label}: {rule_id} is a new rule with no code for it")
        orders = [rule["evaluation"]["order"] for rule in self.sorting_rules]
        if len(set(orders)) != len(orders):
            raise PolicyError(f"{self.label}: two sorting rules have the same place in the order")
        for rule in self.sorting_rules:
            check_condition(rule["evaluation"]["when"])
            if rule["evaluation"]["outcome_group"] not in ("EXCLUDED", "INVALID"):
                raise PolicyError(f"{self.label}: {rule['rule_id']} has an unknown group")
        gate = self.target["completeness_gate"]["minimum"]
        if gate != self.rules[COMPLETENESS_RULE]["evaluation"]["threshold"]:
            raise PolicyError(f"{self.label}: KPI-01 and KPI-04 disagree on completeness")

    @property
    def policy_id(self) -> str:
        return str(self.document["policy"]["policy_id"])

    @property
    def version(self) -> str:
        return str(self.document["policy"]["version"])

    @property
    def label(self) -> str:
        return f"{self.policy_id} version {self.version}"

    @property
    def effective_from(self) -> date:
        return date.fromisoformat(self.document["policy"]["effective_date"])

    @cached_property
    def fingerprint(self) -> str:
        return fingerprint(self.document)

    @cached_property
    def rules(self) -> dict[str, Json]:
        return {rule["rule_id"]: rule for rule in self.document["rules"]}

    @cached_property
    def sorting_rules(self) -> list[Json]:
        """The rules that exclude or refuse a record, in the order the policy gives them."""
        found = [r for r in self.document["rules"] if r["rule_type"] == "RECORD_CLASSIFICATION"]
        return sorted(found, key=lambda rule: int(rule["evaluation"]["order"]))

    @property
    def target(self) -> Json:
        evaluation: Json = self.rules[TARGET_RULE]["evaluation"]
        return evaluation

    @cached_property
    def department_codes(self) -> dict[str, str]:
        return {
            clean_name(alias): department["code"]
            for department in self.document["departments"]
            for alias in department["aliases"]
        }

    @cached_property
    def departments(self) -> dict[str, str]:
        return {d["code"]: d["name"] for d in self.document["departments"]}

    @cached_property
    def targets(self) -> dict[str, dict[str, int]]:
        return {d["code"]: d["targets"] for d in self.document["departments"]}

    @cached_property
    def statuses(self) -> dict[str, str]:
        return {
            spelling.casefold(): status
            for status, spellings in self.document["status_vocabulary"].items()
            for spelling in spellings
        }

    @cached_property
    def time_formats(self) -> dict[str, str]:
        return {s["code"]: s["strptime"] for s in self.document["data_sources"]}

    def severity(self, percent: Fraction) -> str | None:
        """How serious this compliance rate is. None when it meets the target."""
        for band in self.rules[TARGET_RULE]["severity_bands"]:
            low, high = exact(band["min_inclusive"]), exact(band["max_exclusive"])
            if low <= percent < high:
                return str(band["severity"])
        return None


def exact(number: float) -> Fraction:
    """85.1 as 851/10, not as the nearest binary number."""
    return Fraction(str(number))


# --- Which version applies -------------------------------------------------------------


def next_month(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def version_for(month: date, versions: Iterable[Policy]) -> Policy:
    """The version in force for a month (SOP clause 14.3), never simply the newest one."""
    ordered = sorted(versions, key=lambda policy: policy.effective_from)
    dates = [policy.effective_from for policy in ordered]
    if len(set(dates)) != len(dates):
        raise PolicyError("two policy versions start on the same day")
    for policy in ordered:
        if month < policy.effective_from < next_month(month):
            raise PolicyError(
                f"{policy.label} starts part way through {month:%B %Y}. The SOP doesn't say how "
                "to judge such a month, so someone has to decide first."
            )
    in_force = [policy for policy in ordered if policy.effective_from <= month]
    if not in_force:
        raise PolicyError(f"no policy version was in force in {month:%B %Y}")
    return in_force[-1]
