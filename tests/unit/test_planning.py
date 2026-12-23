"""Plan checking: the code that stands between the Planner and the MCP tools."""

import json
from typing import Any

from data.generator.scenario import DEPARTMENTS, FIRST_DAY, LAST_DAY
from hospitalops.domain import DATA_FIRST_DAY, DATA_LAST_DAY, DEPARTMENT_NAMES
from hospitalops.graph.planning import MAX_DATA_CALLS, check_plan
from hospitalops.graph.schemas import AnalysisPlan, Report, Scope
from hospitalops.graph.state import ToolCall
from tests.fakes import ORTHO_PLAN, plan


def request(**changes: Any) -> dict[str, Any]:
    return dict(ORTHO_PLAN["data_requests"][0]) | changes  # type: ignore[index]


def test_domain_matches_the_generator() -> None:
    assert (DATA_FIRST_DAY, DATA_LAST_DAY) == (FIRST_DAY, LAST_DAY)
    assert {d.code: d.name for d in DEPARTMENTS} == {
        k.value: v for k, v in DEPARTMENT_NAMES.items()
    }


def test_policy_scopes_are_the_departments_and_all() -> None:
    assert {s.value for s in Scope} == {d.value for d in DEPARTMENT_NAMES} | {"ALL"}


def test_the_plan_schema_has_no_type_choices() -> None:
    # Groq's strict mode refuses anyOf and oneOf, so the schema must not contain them.
    text = json.dumps(AnalysisPlan.model_json_schema())
    assert "anyOf" not in text and "oneOf" not in text
    assert "anyOf" not in json.dumps(Report.model_json_schema())


def test_a_good_plan_becomes_calls_and_queries() -> None:
    checked = check_plan(plan(), max_tool_calls=25)
    assert checked.errors == []
    assert [c.tool for c in checked.calls] == ["compare_periods"] * 3
    assert checked.calls[0].arguments == {
        "kpi": "avg_wait_min",
        "a_start": "2026-10-01",
        "a_end": "2026-10-31",
        "b_start": "2026-11-01",
        "b_end": "2026-11-30",
        "department": "ORTHO",
    }
    assert [q.text for q in checked.queries] == ["outpatient waiting time standard"]


def test_call_ids_depend_only_on_tool_and_arguments() -> None:
    a = ToolCall.create("compute_kpi", {"kpi": "visits", "department": "ED"})
    b = ToolCall.create("compute_kpi", {"department": "ED", "kpi": "visits"})
    c = ToolCall.create("compute_kpi", {"kpi": "visits", "department": "ORTHO"})
    assert a.call_id == b.call_id != c.call_id
    assert a.call_id.startswith("T-") and len(a.call_id) == 10


def test_every_department_and_duplicates() -> None:
    every = request(analysis="value", departments=[*DEPARTMENT_NAMES, "ED"])
    checked = check_plan(plan(data_requests=[every, every], policy_queries=[]), 25)
    assert len(checked.calls) == 8  # one per department, duplicates removed


def test_custom_periods_must_be_inside_the_data() -> None:
    outside = request(analysis="value", period="custom", start="2026-08-01", end="2026-09-30")
    backwards = request(analysis="value", period="custom", start="2026-11-10", end="2026-11-01")
    missing = request(analysis="value", period="custom", start="", end="")
    errors = check_plan(plan(data_requests=[outside, backwards, missing]), 25).errors
    assert len(errors) == 3
    assert "covers only 2026-09-02 to 2026-11-30" in errors[0]
    assert "before the start" in errors[1]
    assert "YYYY-MM-DD" in errors[2]


def test_compare_needs_a_different_baseline() -> None:
    none = request(baseline="none")
    same = request(baseline="november")
    errors = check_plan(plan(data_requests=[none, same]), 25).errors
    assert any("baseline: a period is required" in e for e in errors)
    assert any("same as the period" in e for e in errors)


def test_short_trends_and_caps_are_refused() -> None:
    short = request(analysis="trend", period="custom", start="2026-11-01", end="2026-11-05")
    assert "at least 14 days" in check_plan(plan(data_requests=[short]), 25).errors[0]
    kpis = ["visits", "avg_wait_min"]
    big = [request(analysis="value", kpi=k, departments=list(DEPARTMENT_NAMES)) for k in kpis]
    errors = check_plan(plan(data_requests=big), 25).errors
    assert f"the limit is {MAX_DATA_CALLS}" in errors[0]
    assert "more than 3 tool calls" in check_plan(plan(), max_tool_calls=3).errors[0]


def test_an_empty_plan_is_refused_but_out_of_scope_is_not_an_error() -> None:
    assert "asks for nothing" in check_plan(plan(data_requests=[], policy_queries=[]), 25).errors[0]
    checked = check_plan(plan(out_of_scope="about one patient"), 25)
    assert checked.errors == [] and checked.calls == []
