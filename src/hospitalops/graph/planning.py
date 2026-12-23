"""Turn the Planner's plan into MCP calls, or say exactly what is wrong with it.

This is plain code on purpose. The model only chooses from fixed lists; this file decides
which tools run, with which arguments, and refuses anything outside the data or the caps.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from hospitalops.domain import DATA_FIRST_DAY, DATA_LAST_DAY
from hospitalops.graph.schemas import Analysis, AnalysisPlan, DataRequest, Period, PolicyQuery
from hospitalops.graph.state import ToolCall

MAX_DATA_CALLS = 12
MAX_POLICY_QUERIES = 3
MIN_TREND_DAYS = 14

PERIODS: dict[Period, tuple[date, date]] = {
    Period.LAST_30_DAYS: (DATA_LAST_DAY - timedelta(days=29), DATA_LAST_DAY),
    Period.PREVIOUS_30_DAYS: (
        DATA_LAST_DAY - timedelta(days=59),
        DATA_LAST_DAY - timedelta(days=30),
    ),
    Period.ALL_DATA: (DATA_FIRST_DAY, DATA_LAST_DAY),
    Period.SEPTEMBER: (DATA_FIRST_DAY, date(2026, 9, 30)),
    Period.OCTOBER: (date(2026, 10, 1), date(2026, 10, 31)),
    Period.NOVEMBER: (date(2026, 11, 1), date(2026, 11, 30)),
}

TOOLS = {
    Analysis.VALUE: "compute_kpi",
    Analysis.COMPARE: "compare_periods",
    Analysis.ANOMALIES: "detect_anomalies",
    Analysis.TREND: "trend_test",
    Analysis.BY_HOUR: "get_waits_by_hour",
}


@dataclass
class CheckedPlan:
    calls: list[ToolCall] = field(default_factory=list)
    queries: list[PolicyQuery] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def resolve(
    period: Period, start: str, end: str, what: str, errors: list[str]
) -> tuple[date, date] | None:
    """The first and last day of a period, or None after adding an error."""
    if period is Period.NONE:
        errors.append(
            f"{what}: a period is required. A compare needs a baseline; "
            "for a single period use value instead"
            if what.endswith("baseline")
            else f"{what}: a period is required"
        )
        return None
    if period is not Period.CUSTOM:
        return PERIODS[period]
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        errors.append(f"{what}: a custom period needs start and end dates as YYYY-MM-DD")
        return None
    if last < first:
        errors.append(f"{what}: the end {last} is before the start {first}")
    elif first < DATA_FIRST_DAY or last > DATA_LAST_DAY:
        errors.append(f"{what}: the data covers only {DATA_FIRST_DAY} to {DATA_LAST_DAY}")
    else:
        return first, last
    return None


def calls_for(request: DataRequest, number: int, errors: list[str]) -> list[ToolCall]:
    what = f"data request {number}"
    period = resolve(request.period, request.start, request.end, what, errors)
    if not request.departments:
        errors.append(f"{what}: list at least one department")
    if period is None:
        return []
    first, last = period
    if request.analysis is Analysis.TREND and (last - first).days + 1 < MIN_TREND_DAYS:
        errors.append(f"{what}: a trend needs a period of at least {MIN_TREND_DAYS} days")
        return []
    arguments = {"start": first.isoformat(), "end": last.isoformat()}
    if request.analysis is not Analysis.BY_HOUR:
        arguments["kpi"] = request.kpi.value
    if request.analysis is Analysis.COMPARE:
        baseline = resolve(
            request.baseline,
            request.baseline_start,
            request.baseline_end,
            f"{what} (compare) baseline",
            errors,
        )
        if baseline is None:
            return []
        if baseline == period:
            errors.append(f"{what}: the baseline is the same as the period")
            return []
        arguments = {
            "kpi": request.kpi.value,
            "a_start": baseline[0].isoformat(),
            "a_end": baseline[1].isoformat(),
            "b_start": first.isoformat(),
            "b_end": last.isoformat(),
        }
    tool = TOOLS[request.analysis]
    return [
        ToolCall.create(tool, {**arguments, "department": department.value})
        for department in dict.fromkeys(request.departments)
    ]


def check_plan(plan: AnalysisPlan, max_tool_calls: int) -> CheckedPlan:
    """Expand a plan into tool calls and policy queries, or list every problem in it."""
    checked = CheckedPlan()
    if plan.out_of_scope:
        return checked
    calls: dict[str, ToolCall] = {}
    for number, request in enumerate(plan.data_requests, start=1):
        for call in calls_for(request, number, checked.errors):
            calls.setdefault(call.call_id, call)
    queries = list({(q.text.strip(), q.department): q for q in plan.policy_queries}.values())
    for query in queries:
        if not 3 <= len(query.text.strip()) <= 500:
            checked.errors.append("each policy query must be 3 to 500 characters")
    if not calls and not queries and not checked.errors:
        checked.errors.append("the plan asks for nothing: add data requests or policy queries")
    if len(calls) > MAX_DATA_CALLS:
        checked.errors.append(
            f"the plan needs {len(calls)} data calls; the limit is {MAX_DATA_CALLS}"
        )
    if len(queries) > MAX_POLICY_QUERIES:
        checked.errors.append(
            f"the plan has {len(queries)} policy queries; the limit is {MAX_POLICY_QUERIES}"
        )
    if len(calls) + len(queries) > max_tool_calls:
        checked.errors.append(f"the plan needs more than {max_tool_calls} tool calls in all")
    if not checked.errors:
        checked.calls, checked.queries = list(calls.values()), queries
    return checked
