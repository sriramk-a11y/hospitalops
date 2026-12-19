"""Simulate the hospital day by day.

Waits are not drawn from a distribution. They come out of a queue: patients arrive,
and the next free clinician sees them. So if staffing falls, waits rise for the same
reason they would in a real clinic, and the numbers stay consistent with each other.
"""

import heapq
import math
import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from data.generator import scenario as sc

Value = int | str | None
Row = tuple[Value, ...]

COLUMNS: dict[str, tuple[str, ...]] = {
    "departments": (
        "department_id",
        "code",
        "name",
        "opens_at",
        "closes_at",
        "open_sundays",
    ),
    "clinicians": ("clinician_id", "department_id", "staff_code", "grade"),
    "staff_shifts": ("shift_id", "clinician_id", "department_id", "starts_at", "ends_at"),
    "appointments": ("appointment_id", "department_id", "booked_on", "scheduled_at", "status"),
    "visits": (
        "visit_id",
        "department_id",
        "clinician_id",
        "appointment_id",
        "arrival_mode",
        "triage_level",
        "arrived_at",
        "consult_started_at",
        "departed_at",
    ),
    "wait_events": ("wait_event_id", "visit_id", "stage", "started_at", "ended_at"),
}

HOUR = 3600
SLOT = 600  # appointments start every ten minutes


@dataclass
class Patient:
    """Times are seconds after midnight."""

    arrived: int
    registered: int
    ready: int  # when the wait for a clinician starts
    appointment_id: int | None = None
    triage_level: int | None = None


@dataclass(frozen=True)
class Consult:
    patient: Patient
    clinician_id: int
    started: int
    ended: int


@dataclass
class Tables:
    rows: dict[str, list[Row]] = field(default_factory=lambda: {name: [] for name in COLUMNS})

    def add(self, table: str, *values: Value) -> int:
        row_id = len(self.rows[table]) + 1
        self.rows[table].append((row_id, *values))
        return row_id


def lognormal(rng: random.Random, mean: float, sigma: float) -> float:
    """A right-skewed value with the given mean, like most service times."""
    return rng.lognormvariate(math.log(mean) - sigma**2 / 2, sigma)


def consult_lengths(rng: random.Random, mean_minutes: float) -> Iterator[int]:
    while True:
        yield max(180, int(60 * lognormal(rng, mean_minutes, 0.45)))


def stamp(day: date, seconds: int) -> str:
    moment = datetime.combine(day, time()) + timedelta(seconds=seconds)
    return moment.isoformat(sep=" ")


def pick_second(rng: random.Random, first_hour: int, weights: tuple[float, ...]) -> int:
    hour = rng.choices(range(len(weights)), weights=weights)[0]
    return (first_hour + hour) * HOUR + rng.randrange(HOUR)


def serve(
    patients: list[Patient],
    shifts: list[tuple[int, int, int]],
    closes: int,
    consult_seconds: Iterator[int],
) -> list[Consult]:
    """Give each patient the clinician who has been free longest.

    ``shifts`` holds (start, end, clinician_id). Clinicians on the closing shift stay
    until the queue is empty. Urgent patients (triage 1 and 2) go first.
    """
    arrivals = sorted(patients, key=lambda p: (p.ready, p.arrived))
    # (next free at, idle since, clinician, shift end)
    free: list[tuple[int, int, int, float]] = [
        (start, start, clinician, math.inf if end >= closes else end)
        for start, end, clinician in shifts
    ]
    heapq.heapify(free)
    waiting: list[tuple[int, int, int]] = []
    consults: list[Consult] = []
    upcoming = 0
    while upcoming < len(arrivals) or waiting:
        now, idle_since, clinician, shift_end = heapq.heappop(free)
        if now >= shift_end:
            continue  # shift over; someone on a later shift takes the next patient
        while upcoming < len(arrivals) and arrivals[upcoming].ready <= now:
            patient = arrivals[upcoming]
            urgent = patient.triage_level is not None and patient.triage_level <= 2
            heapq.heappush(waiting, (0 if urgent else 1, patient.ready, upcoming))
            upcoming += 1
        if not waiting:
            heapq.heappush(free, (arrivals[upcoming].ready, idle_since, clinician, shift_end))
            continue
        patient = arrivals[heapq.heappop(waiting)[2]]
        ended = now + next(consult_seconds)
        consults.append(Consult(patient, clinician, now, ended))
        heapq.heappush(free, (ended, ended, clinician, shift_end))
    return sorted(consults, key=lambda c: (c.patient.arrived, c.started, c.clinician_id))


def build_roster(tables: Tables, dept: sc.Department) -> list[int]:
    """Enough clinicians to cover every shift, with some to spare."""
    size = dept.on_shift * 4 if dept.emergency else dept.on_shift + 3
    grades = ("consultant", "registrar", "registrar", "resident")
    return [
        tables.add(
            "clinicians",
            dept.department_id,
            f"{dept.code}-{n + 1:02d}",
            grades[n % len(grades)],
        )
        for n in range(size)
    ]


def plan_shifts(
    tables: Tables, dept: sc.Department, day: date, roster: list[int]
) -> list[tuple[int, int, int]]:
    hours = [(0, 8), (8, 16), (16, 24)] if dept.emergency else [(dept.opens, dept.closes)]
    staff = sc.staff_on_shift(dept, day)
    offset = (day - sc.FIRST_DAY).days * staff * len(hours)
    shifts = []
    for index, (start, end) in enumerate(hours):
        for n in range(staff):
            clinician = roster[(offset + index * staff + n) % len(roster)]
            tables.add(
                "staff_shifts",
                clinician,
                dept.department_id,
                stamp(day, start * HOUR),
                stamp(day, end * HOUR),
            )
            shifts.append((start * HOUR, end * HOUR, clinician))
    return shifts


def make_patient(rng: random.Random, dept: sc.Department, arrived: int) -> Patient:
    registered = arrived + int(60 * lognormal(rng, 4.5, 0.5))
    if not dept.emergency:
        return Patient(arrived, registered, registered)
    level = rng.choices((1, 2, 3, 4, 5), weights=(1, 10, 42, 35, 12))[0]
    ready = registered + int(60 * lognormal(rng, 2.0 if level <= 2 else 6.0, 0.5))
    return Patient(arrived, registered, ready, triage_level=level)


def outpatient_arrivals(
    rng: random.Random, tables: Tables, dept: sc.Department, day: date, visits: int
) -> list[Patient]:
    """Book appointments, decide who turns up, then add walk-ins."""
    patients = []
    show_rate = 1 - sc.CANCEL_RATE - sc.no_show_probability(round(dept.lead_days))
    for _ in range(round(visits * sc.APPOINTMENT_SHARE / show_rate)):
        slot = pick_second(rng, dept.opens, sc.OUTPATIENT_HOURS) // SLOT * SLOT
        lead = min(90, int(rng.expovariate(1 / dept.lead_days)))
        draw = rng.random()
        if draw < sc.CANCEL_RATE:
            status = "cancelled"
        elif draw < sc.CANCEL_RATE + sc.no_show_probability(lead):
            status = "no_show"
        else:
            status = "completed"
        appointment_id = tables.add(
            "appointments",
            dept.department_id,
            (day - timedelta(days=lead)).isoformat(),
            stamp(day, slot),
            status,
        )
        if status == "completed":
            early_or_late = int(60 * min(25.0, max(-30.0, rng.gauss(-8, 9))))
            patient = make_patient(rng, dept, slot + early_or_late)
            patient.appointment_id = appointment_id
            patients.append(patient)
    for _ in range(round(visits * (1 - sc.APPOINTMENT_SHARE))):
        arrived = pick_second(rng, dept.opens, sc.OUTPATIENT_HOURS)
        patients.append(make_patient(rng, dept, arrived))
    return patients


def record(tables: Tables, dept: sc.Department, day: date, consults: list[Consult]) -> None:
    for consult in consults:
        patient = consult.patient
        visit_id = tables.add(
            "visits",
            dept.department_id,
            consult.clinician_id,
            patient.appointment_id,
            "walk_in" if patient.appointment_id is None else "appointment",
            patient.triage_level,
            stamp(day, patient.arrived),
            stamp(day, consult.started),
            stamp(day, consult.ended),
        )
        stages = [("registration", patient.arrived, patient.registered)]
        if dept.emergency:
            stages.append(("triage", patient.registered, patient.ready))
        stages.append(("consultation", patient.ready, consult.started))
        for stage, started, ended in stages:
            tables.add("wait_events", visit_id, stage, stamp(day, started), stamp(day, ended))


def generate(seed: int) -> Tables:
    tables = Tables()
    rosters = {}
    for dept in sc.DEPARTMENTS:
        tables.add(
            "departments",
            dept.code,
            dept.name,
            f"{dept.opens:02d}:00",
            f"{dept.closes:02d}:00",
            "true" if dept.emergency else "false",
        )
        rosters[dept.code] = build_roster(tables, dept)
    for offset in range(sc.DAYS):
        day = sc.FIRST_DAY + timedelta(days=offset)
        for dept in sc.DEPARTMENTS:
            expected = sc.expected_visits(dept, day)
            if not expected:
                continue
            # A separate random stream per department and day: changing one
            # department's settings does not reshuffle the others.
            rng = random.Random(f"{seed}:{dept.code}:{day.isoformat()}")
            visits = round(expected * rng.gauss(1, 0.05))
            shifts = plan_shifts(tables, dept, day, rosters[dept.code])
            if dept.emergency:
                patients = [
                    make_patient(rng, dept, pick_second(rng, 0, sc.EMERGENCY_HOURS))
                    for _ in range(visits)
                ]
            else:
                patients = outpatient_arrivals(rng, tables, dept, day, visits)
            lengths = consult_lengths(rng, dept.consult_minutes)
            record(tables, dept, day, serve(patients, shifts, dept.closes * HOUR, lengths))
    return tables
