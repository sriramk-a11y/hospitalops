"""What the synthetic hospital looks like, including the patterns planted in it.

Every planted pattern lives in this file so the benchmark can later check whether the
workflow finds it. docs/data-dictionary.md describes them for readers.
"""

from dataclasses import dataclass
from datetime import date, timedelta

FIRST_DAY = date(2026, 9, 2)
DAYS = 90
LAST_DAY = FIRST_DAY + timedelta(days=DAYS - 1)
# The "last 30 days" of the data, when the Orthopaedics and Cardiology patterns apply.
SHIFT_DAY = LAST_DAY - timedelta(days=29)


@dataclass(frozen=True)
class Department:
    department_id: int
    code: str
    name: str
    daily_visits: int  # on an average weekday
    on_shift: int  # clinicians per shift
    consult_minutes: float  # average consultation length
    lead_days: float = 8.0  # average days between booking and appointment
    opens: int = 9
    closes: int = 17
    emergency: bool = False


DEPARTMENTS = (
    Department(1, "GENMED", "General Medicine", 125, 9, 25),
    Department(2, "ORTHO", "Orthopaedics", 78, 6, 26),
    Department(3, "CARDIO", "Cardiology", 60, 5, 29),
    Department(4, "PAEDS", "Paediatrics", 85, 6, 23),
    # Planted: long booking lead times, which raise the no-show rate.
    Department(5, "DERM", "Dermatology", 62, 4, 20, lead_days=30.0),
    Department(6, "OBGYN", "Obstetrics and Gynaecology", 62, 5, 26),
    Department(7, "ENT", "Ear, Nose and Throat", 50, 4, 21),
    Department(8, "ED", "Emergency", 125, 5, 34, opens=0, closes=24, emergency=True),
)

# Monday to Sunday, relative to an average weekday.
OUTPATIENT_WEEK = (1.12, 1.04, 1.0, 0.97, 0.95, 0.55, 0.0)
EMERGENCY_WEEK = (1.05, 0.97, 0.95, 0.96, 1.02, 1.08, 1.04)

# Relative arrivals for each opening hour.
OUTPATIENT_HOURS = (1.35, 1.35, 1.2, 0.9, 0.75, 0.9, 0.8)
# Planted: Emergency peaks from 17:00 to 22:00.
EMERGENCY_HOURS = (
    *(0.45, 0.35, 0.3, 0.3, 0.3, 0.4, 0.55, 0.75),
    *(0.95, 1.05, 1.1, 1.1, 1.05, 1.0, 1.0, 1.05),
    *(1.2, 1.7, 1.9, 1.9, 1.75, 1.5, 0.95, 0.65),
)

CANCEL_RATE = 0.06
APPOINTMENT_SHARE = 0.7


def staff_on_shift(dept: Department, day: date) -> int:
    staff = dept.on_shift
    if day.weekday() == 5 and not dept.emergency:
        staff = round(staff * 0.6)  # Saturday clinics run with a smaller team
    if day >= SHIFT_DAY:
        if dept.code == "ORTHO":
            staff -= 1  # Planted: fewer clinicians, same demand, so waits climb
        elif dept.code == "CARDIO":
            staff += 1  # Planted decoy: demand and staffing rise together
    return staff


def expected_visits(dept: Department, day: date) -> float:
    week = EMERGENCY_WEEK if dept.emergency else OUTPATIENT_WEEK
    visits = dept.daily_visits * week[day.weekday()]
    if dept.code == "CARDIO" and day >= SHIFT_DAY:
        visits *= 1.2
    return visits


def no_show_probability(lead_days: int) -> float:
    return min(0.30, 0.05 + 0.005 * lead_days)
