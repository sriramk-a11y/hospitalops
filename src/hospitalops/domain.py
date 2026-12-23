"""The vocabulary shared by the MCP servers: departments, KPIs and periods.

Tools accept these enums instead of free text, so a model cannot ask for a department
or a KPI that does not exist.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

# The synthetic data covers these days. A test checks they match the generator.
DATA_FIRST_DAY = date(2026, 9, 2)
DATA_LAST_DAY = date(2026, 11, 30)
MAX_PERIOD_DAYS = 366
MIN_RECORDS = 30  # POL-020: do not compare fewer than 30 visits


class Department(StrEnum):
    GENMED = "GENMED"
    ORTHO = "ORTHO"
    CARDIO = "CARDIO"
    PAEDS = "PAEDS"
    DERM = "DERM"
    OBGYN = "OBGYN"
    ENT = "ENT"
    ED = "ED"


DEPARTMENT_NAMES = {
    Department.GENMED: "General Medicine",
    Department.ORTHO: "Orthopaedics",
    Department.CARDIO: "Cardiology",
    Department.PAEDS: "Paediatrics",
    Department.DERM: "Dermatology",
    Department.OBGYN: "Obstetrics and Gynaecology",
    Department.ENT: "Ear, Nose and Throat",
    Department.ED: "Emergency",
}


class Kpi(StrEnum):
    VISITS = "visits"
    AVG_WAIT_MIN = "avg_wait_min"
    P90_WAIT_MIN = "p90_wait_min"
    ARRIVALS_PER_HOUR = "arrivals_per_hour"
    STAFF_ON_SHIFT = "staff_on_shift"
    NO_SHOW_RATE = "no_show_rate"
    CANCELLATION_RATE = "cancellation_rate"


@dataclass(frozen=True)
class KpiDefinition:
    unit: str
    meaning: str


KPI_DEFINITIONS = {
    Kpi.VISITS: KpiDefinition("visits", "Patients seen in the period."),
    Kpi.AVG_WAIT_MIN: KpiDefinition(
        "minutes", "Average time from arrival to the start of the consultation."
    ),
    Kpi.P90_WAIT_MIN: KpiDefinition(
        "minutes", "90% of patients waited this long or less, from arrival to consultation."
    ),
    Kpi.ARRIVALS_PER_HOUR: KpiDefinition(
        "visits per hour", "Visits divided by the hours the department was open."
    ),
    Kpi.STAFF_ON_SHIFT: KpiDefinition(
        "clinicians", "Clinicians rostered per session, averaged over all sessions."
    ),
    Kpi.NO_SHOW_RATE: KpiDefinition(
        "percent", "No-shows divided by all booked appointments, including cancelled ones."
    ),
    Kpi.CANCELLATION_RATE: KpiDefinition(
        "percent", "Cancelled appointments divided by all booked appointments."
    ),
}


def period_problem(start: date, end: date) -> str | None:
    """Say what is wrong with a period, or return None. Both days are included."""
    if end < start:
        return f"end ({end}) is before start ({start})"
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        return f"the period is longer than {MAX_PERIOD_DAYS} days"
    return None
