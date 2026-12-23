"""What the two models must return: the Planner's AnalysisPlan and the Writer's Report.

Both are sent to the model as a strict JSON schema, so every field is required and a
missing value is written as null. Groq's strict mode needs exactly that.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from hospitalops.domain import Department, Kpi


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Analysis(StrEnum):
    VALUE = "value"  # one KPI for one period
    COMPARE = "compare"  # one KPI, the period against an earlier baseline
    ANOMALIES = "anomalies"  # single days that stand out
    TREND = "trend"  # a steady rise or fall over the period
    BY_HOUR = "by_hour"  # visits and average wait for each hour of arrival


class Period(StrEnum):
    LAST_30_DAYS = "last_30_days"
    PREVIOUS_30_DAYS = "previous_30_days"
    ALL_DATA = "all_data"
    SEPTEMBER = "september"
    OCTOBER = "october"
    NOVEMBER = "november"
    CUSTOM = "custom"  # use the start and end dates


class DataRequest(Strict):
    analysis: Analysis
    kpi: Kpi = Field(description="For by_hour, use avg_wait_min.")
    departments: list[Department] = Field(description="List all eight for every department.")
    period: Period
    start: str | None = Field(description="YYYY-MM-DD, only when period is custom, else null.")
    end: str | None = Field(description="YYYY-MM-DD, only when period is custom, else null.")
    baseline: Period | None = Field(
        description="Only for compare: the earlier period to compare against, else null."
    )
    baseline_start: str | None = Field(description="Only for a custom baseline, else null.")
    baseline_end: str | None = Field(description="Only for a custom baseline, else null.")


class PolicyQuery(Strict):
    text: str = Field(description="A short search query about hospital policy.")
    department: Department | None = Field(description="Limit to one department, or null.")


class AnalysisPlan(Strict):
    out_of_scope: str | None = Field(
        description="If the question cannot be answered from operations data and policies, "
        "say why. Otherwise null."
    )
    data_requests: list[DataRequest]
    policy_queries: list[PolicyQuery]


class Claim(Strict):
    text: str
    evidence: list[str] = Field(
        description="Ids of the tool results (such as T-3fa21c09) and policy passages "
        "(such as POL-001#2) that support this text."
    )


class Report(Strict):
    summary: str = Field(description="Two or three sentences that answer the question.")
    findings: list[Claim] = Field(description="What the data shows. Every number is cited.")
    hypotheses: list[Claim] = Field(
        description="Possible contributing factors. These are not proven causes."
    )
    policy_points: list[Claim] = Field(description="What the policies say that is relevant.")
    limitations: list[str]
    recommendations: list[Claim]
