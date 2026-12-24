"""What the models must return: the Planner's AnalysisPlan, the Writer's Report and the
judge's JudgeReport.

All are sent to the model as a strict JSON schema, so every field is required. Groq's
strict mode also refuses a choice between types (such as "an enum or null"), so an unused
value is an empty string or a "none" member instead of null.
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
    NONE = "none"  # only for a baseline that is not needed


class Scope(StrEnum):
    """Where to search policies: one department, or ALL. A test keeps it in step."""

    GENMED = "GENMED"
    ORTHO = "ORTHO"
    CARDIO = "CARDIO"
    PAEDS = "PAEDS"
    DERM = "DERM"
    OBGYN = "OBGYN"
    ENT = "ENT"
    ED = "ED"
    ALL = "ALL"


class DataRequest(Strict):
    analysis: Analysis
    kpi: Kpi = Field(description="For by_hour, use avg_wait_min.")
    departments: list[Department] = Field(description="List all eight for every department.")
    period: Period
    start: str = Field(description="YYYY-MM-DD when period is custom, else empty.")
    end: str = Field(description="YYYY-MM-DD when period is custom, else empty.")
    baseline: Period = Field(
        description="For compare: the earlier period to compare against. Otherwise none."
    )
    baseline_start: str = Field(description="YYYY-MM-DD for a custom baseline, else empty.")
    baseline_end: str = Field(description="YYYY-MM-DD for a custom baseline, else empty.")


class PolicyQuery(Strict):
    text: str = Field(description="A short search query about hospital policy.")
    department: Scope = Field(description="One department, or ALL for every policy.")


class AnalysisPlan(Strict):
    out_of_scope: str = Field(
        description="If the question cannot be answered from operations data and policies, "
        "say why. Otherwise empty."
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


class Support(StrEnum):
    SUPPORTED = "supported"
    PARTLY = "partly"
    UNSUPPORTED = "unsupported"


class Verdict(Strict):
    claim: str = Field(description="The id of the claim, such as findings-1.")
    support: Support
    reason: str = Field(description="Under 15 words that say why. Empty when supported.")


class JudgeReport(Strict):
    verdicts: list[Verdict] = Field(description="One verdict for every claim.")
