"""The dataset is reproducible, consistent, and contains the patterns we planted."""

import json
from collections import defaultdict
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from statistics import mean

import pytest

from data.generator import scenario as sc
from data.generator.__main__ import DEFAULT_SEED, hashes, write
from data.generator.simulate import COLUMNS, Patient, Tables, generate, serve

GOLDEN = Path(__file__).with_name("golden_hashes.json")
ORTHO, CARDIO, DERM, ED = 2, 3, 5, 8


@pytest.fixture(scope="module")
def tables() -> Tables:
    return generate(DEFAULT_SEED)


def rows(tables: Tables, name: str) -> list[dict[str, object]]:
    return [dict(zip(COLUMNS[name], row, strict=True)) for row in tables.rows[name]]


def when(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


def waits(tables: Tables, department_id: int) -> dict[bool, list[float]]:
    """Minutes from arrival to consultation, split by whether the day is in the last 30."""
    result: dict[bool, list[float]] = defaultdict(list)
    for visit in rows(tables, "visits"):
        if visit["department_id"] == department_id:
            arrived = when(visit["arrived_at"])
            wait = when(visit["consult_started_at"]) - arrived
            result[arrived.date() >= sc.SHIFT_DAY].append(wait.total_seconds() / 60)
    return result


def test_seed_gives_byte_identical_files(tables: Tables, tmp_path: Path) -> None:
    """The golden hashes also catch differences between machines and Python versions."""
    write(DEFAULT_SEED, tmp_path)
    written = json.loads((tmp_path / "manifest.json").read_text())["sha256"]
    assert written == hashes(tables) == json.loads(GOLDEN.read_text())


def test_another_seed_gives_other_data(tables: Tables) -> None:
    assert hashes(generate(DEFAULT_SEED + 1))["visits"] != hashes(tables)["visits"]


def test_size_and_period(tables: Tables) -> None:
    days = {when(v["arrived_at"]).date() for v in rows(tables, "visits")}
    assert (min(days), max(days), len(days)) == (sc.FIRST_DAY, sc.LAST_DAY, sc.DAYS)
    assert 45_000 <= len(tables.rows["visits"]) <= 55_000


def test_no_clinician_sees_two_patients_at_once(tables: Tables) -> None:
    busy: dict[object, list[tuple[datetime, datetime]]] = defaultdict(list)
    for visit in rows(tables, "visits"):
        busy[visit["clinician_id"]].append(
            (when(visit["consult_started_at"]), when(visit["departed_at"]))
        )
    for consults in busy.values():
        consults.sort()
        for (_, ended), (started, _) in pairwise(consults):
            assert started >= ended


def test_planted_ortho_wait_follows_staffing_not_demand(tables: Tables) -> None:
    wait = waits(tables, ORTHO)
    assert mean(wait[True]) > 1.5 * mean(wait[False])

    def per_open_day(name: str, column: str) -> dict[bool, float]:
        daily: dict[object, int] = defaultdict(int)
        for row in rows(tables, name):
            if row["department_id"] == ORTHO:
                daily[when(row[column]).date()] += 1
        return {
            late: mean(n for day, n in daily.items() if (day >= sc.SHIFT_DAY) == late)  # type: ignore[operator]
            for late in (True, False)
        }

    visits = per_open_day("visits", "arrived_at")
    staff = per_open_day("staff_shifts", "starts_at")
    assert visits[True] == pytest.approx(visits[False], rel=0.05)
    assert staff[True] < staff[False] - 0.8


def test_planted_cardiology_decoy_has_more_visits_but_steady_waits(tables: Tables) -> None:
    wait = waits(tables, CARDIO)
    assert mean(wait[True]) < 1.3 * mean(wait[False])


def test_planted_dermatology_no_shows(tables: Tables) -> None:
    booked: dict[object, list[bool]] = defaultdict(list)
    for appointment in rows(tables, "appointments"):
        booked[appointment["department_id"]].append(appointment["status"] == "no_show")
    rates = {dept: mean(missed) for dept, missed in booked.items()}
    assert rates[DERM] > 0.12 > max(rate for dept, rate in rates.items() if dept != DERM)


def test_planted_emergency_evening_peak(tables: Tables) -> None:
    hours: dict[int, int] = defaultdict(int)
    for visit in rows(tables, "visits"):
        if visit["department_id"] == ED:
            hours[when(visit["arrived_at"]).hour] += 1
    assert set(sorted(hours, key=lambda h: hours[h])[-5:]) == {17, 18, 19, 20, 21}


def test_urgent_patients_go_first() -> None:
    patients = [
        Patient(0, 0, 0, triage_level=4),
        Patient(1, 1, 1, triage_level=4),
        Patient(2, 2, 2, triage_level=1),
    ]
    consults = serve(patients, [(0, 100, 7)], closes=100, consult_seconds=iter([10, 10, 10]))
    assert {c.patient.arrived: c.started for c in consults} == {0: 0, 2: 10, 1: 20}


def test_next_shift_takes_over_the_queue() -> None:
    patients = [Patient(0, 0, 0), Patient(1, 1, 1)]
    shifts = [(0, 10, 7), (10, 20, 8)]
    consults = serve(patients, shifts, closes=20, consult_seconds=iter([15, 15]))
    assert [(c.clinician_id, c.started) for c in consults] == [(7, 0), (8, 10)]
