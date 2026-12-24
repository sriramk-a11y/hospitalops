"""Every record goes to exactly one group, for the reason the SOP gives."""

import pytest

from hospitalops.compliance.policy import Policy
from hospitalops.compliance.records import RawRecord, SortedRecord, sort_records
from tests.compliance_data import POLICY, raw, rule, rules_with


def one(**changes: str) -> SortedRecord:
    return sort_records([raw(**changes)], POLICY)[0]


def outcomes(*rows: RawRecord) -> list[str]:
    return [record.outcome for record in sort_records(rows, POLICY)]


START = "consultation_start_timestamp"
END = "consultation_end_timestamp"
REGISTERED = "registration_timestamp"
APPOINTMENT = "appointment_timestamp"
STATUS = "consultation_status"
CREATED = "record_creation_timestamp"
WALK_IN = {"visit_type": "Walk-in", APPOINTMENT: ""}


@pytest.mark.parametrize(
    ("changes", "rule_id", "group"),
    [
        ({"department": "OPD-2"}, "CLS-01", "unusable"),
        ({"department": ""}, "CLS-01", "unusable"),
        ({STATUS: ""}, "CLS-02", "unusable"),
        ({STATUS: "CANC?"}, "CLS-02", "unusable"),
        ({STATUS: "Cancelled"}, "CLS-12", "unusable"),  # but it has a consultation start
        ({STATUS: "Canceled", START: ""}, "CLS-03", "excluded"),
        ({STATUS: "No-Show", START: ""}, "CLS-03", "excluded"),
        ({"visit_type": "Emergency", APPOINTMENT: ""}, "CLS-04", "excluded"),
        ({STATUS: "LWBS", START: ""}, "CLS-05", "excluded"),
        ({"patient_id": ""}, "CLS-06", "unusable"),
        ({"patient_id": "NMH-P-12345"}, "CLS-06", "unusable"),
        ({"appointment_id": " - "}, "CLS-06", "unusable"),
        ({"visit_type": "Online"}, "CLS-06", "unusable"),
        ({STATUS: "Registered", START: ""}, "CLS-07", "unusable"),
        ({REGISTERED: ""}, "CLS-08", "unusable"),
        ({START: ""}, "CLS-09", "unusable"),
        ({APPOINTMENT: ""}, "CLS-10", "unusable"),
        ({START: "2026-06-11 10:20:00"}, "CLS-11", "unusable"),
        ({START: "2026-06-10 09:49:59"}, "CLS-11", "unusable"),
        ({END: "2026-06-10 10:19:00"}, "CLS-13", "unusable"),
        ({CREATED: "2026-06-11 10:21:00"}, "CLS-14", "unusable"),
        ({START: "2026-06-10 15:01:00", END: ""}, "CLS-15", "unusable"),
        # Just inside each limit, or a defect that the SOP says doesn't matter here.
        ({START: "2026-06-10 09:50:00"}, None, "counted"),
        ({CREATED: "2026-06-11 10:20:00"}, None, "counted"),
        ({START: "2026-06-10 15:00:00", END: ""}, None, "counted"),
        ({END: ""}, None, "counted"),
        ({"delay_reason": "Patient shifted to ER"}, None, "counted"),
    ],
)
def test_the_sorting_rules(changes: dict[str, str], rule_id: str | None, group: str) -> None:
    record = one(**changes)
    assert (record.rule_id, record.group) == (rule_id, group)
    assert (record.on_time is None) == (group != "counted")


@pytest.mark.parametrize(
    ("changes", "booking", "waited", "target"),
    [
        ({}, "SCHEDULED", 20, 30),
        ({REGISTERED: "2026-06-10 10:05:00"}, "SCHEDULED", 15, 30),
        ({START: "2026-06-10 09:55:00"}, "SCHEDULED", 0, 30),  # seen early
        ({REGISTERED: "2026-06-10 10:30:00", START: "2026-06-10 11:00:00"}, "SCHEDULED", 30, 30),
        ({REGISTERED: "2026-06-10 10:31:00", START: "2026-06-10 11:00:00"}, "LATE_ARRIVAL", 29, 60),
        (WALK_IN, "WALK_IN", 30, 60),
        ({"visit_type": "Walk-in"}, "SCHEDULED", 20, 30),  # it has an appointment time
        ({"department": "Paeds"}, "SCHEDULED", 20, 20),
        ({**WALK_IN, "department": "gm  opd "}, "WALK_IN", 30, 45),
    ],
)
def test_the_waiting_time(changes: dict[str, str], booking: str, waited: int, target: int) -> None:
    record = one(**({END: ""} | changes))
    assert (record.booking_class, record.waiting_minutes) == (booking, waited)
    assert record.target_minutes == target


@pytest.mark.parametrize(
    ("start", "on_time"),
    [("10:30:00", True), ("10:30:59", True), ("10:31:00", False)],
)
def test_the_target_minute_itself_is_on_time(start: str, on_time: bool) -> None:
    assert one(**{START: f"2026-06-10 {start}"}).on_time is on_time


@pytest.mark.parametrize(
    ("source", "text", "month"),
    [("KIOSK", "06/07/2026 14:05", 7), ("TELE_BOOKING", "06/07/2026 02:05 PM", 6)],
)
def test_a_date_is_read_in_its_own_sources_format(source: str, text: str, month: int) -> None:
    record = one(
        data_source=source,
        registration_timestamp=text,
        appointment_timestamp=text,
        consultation_start_timestamp=text,
        consultation_end_timestamp="",
        record_creation_timestamp=text,
    )
    assert (record.month.month, record.group) == (month, "counted")


def test_a_time_in_another_format_is_missing_and_never_guessed() -> None:
    assert one(**{START: "10/06/2026 10:20"}).rule_id == "CLS-09"


def test_the_month_comes_from_the_appointment_first() -> None:
    late_entry = one(**{REGISTERED: "2026-07-01 09:00:00", START: ""})
    assert late_entry.month.month == 6
    assert one(**WALK_IN, **{START: "", REGISTERED: "2026-07-01 09:00:00"}).month.month == 7


# --- Duplicates ------------------------------------------------------------------------


def test_the_same_appointment_written_differently_is_one_visit() -> None:
    full = raw(patient_id="NMH-P-123456", appointment_id="APT-2606-001")
    thin = raw(patient_id="123456", appointment_id="apt2606001", **{START: ""})
    kept, copy = sort_records([full, thin], POLICY)
    assert kept.group == "counted"
    assert (copy.group, copy.rule_id, copy.duplicate_of) == ("duplicate", "DED-01", kept.record_id)


def test_the_fuller_record_is_kept_wherever_it_stands() -> None:
    same = {"patient_id": "123456", "appointment_id": "A1"}
    assert outcomes(raw(**same, **{START: ""}), raw(**same)) == ["DUPLICATE", "ELIGIBLE"]


def test_equal_records_keep_the_one_created_first_and_then_the_lowest_number() -> None:
    same = {"patient_id": "123456", "appointment_id": "A1"}
    later = {CREATED: "2026-06-10 09:55:00"}
    assert outcomes(raw(**same, **later), raw(**same)) == ["DUPLICATE", "ELIGIBLE"]
    assert outcomes(raw(**same), raw(**same)) == ["ELIGIBLE", "DUPLICATE"]


@pytest.mark.parametrize(
    ("second", "expected"),
    [("10:50:00", ["ELIGIBLE", "DUPLICATE"]), ("10:51:00", ["ELIGIBLE", "ELIGIBLE"])],
)
def test_a_second_registration_within_an_hour_is_a_duplicate(
    second: str, expected: list[str]
) -> None:
    times = {REGISTERED: f"2026-06-10 {second}", START: "", APPOINTMENT: "2026-06-10 11:00:00"}
    again = raw(patient_id="123456", **times, consultation_end_timestamp="")
    if expected[1] == "ELIGIBLE":
        again |= {START: "2026-06-10 11:05:00"}
    assert outcomes(raw(patient_id="123456"), again) == expected


def test_the_hour_counts_from_the_first_registration_not_the_last() -> None:
    rows = [
        raw(
            patient_id="123456",
            visit_type="Walk-in",
            appointment_timestamp="",
            registration_timestamp=f"2026-06-10 {time}:00",
            consultation_start_timestamp="2026-06-10 11:30:00",
            consultation_end_timestamp="",
        )
        for time in ("09:00", "09:50", "10:40")
    ]
    assert outcomes(*rows) == ["ELIGIBLE", "DUPLICATE", "ELIGIBLE"]


def test_other_visits_of_the_same_patient_are_not_duplicates() -> None:
    first = raw(patient_id="123456")
    assert outcomes(first, raw(patient_id="123456", department="Cardio")) == ["ELIGIBLE"] * 2
    cancelled = raw(patient_id="123456", **{STATUS: "Cancelled", START: ""})
    assert outcomes(first, cancelled) == ["ELIGIBLE", "EXC_CANCELLED_NOSHOW"]


@pytest.mark.parametrize(
    ("start", "kept"),
    [("10:25:00", "ELIGIBLE"), ("10:26:00", "INV_CONFLICTING_DUPLICATE")],
)
def test_duplicates_that_disagree_on_the_start_are_unusable(start: str, kept: str) -> None:
    same = {"patient_id": "123456", "appointment_id": "A1"}
    rows = [raw(**same), raw(**same, **{START: f"2026-06-10 {start}"})]
    assert outcomes(*rows) == [kept, "DUPLICATE"]


@pytest.mark.parametrize("other", ["654321", ""])
def test_one_appointment_for_different_patients_is_never_merged(other: str) -> None:
    rows = [
        raw(patient_id="123456", appointment_id="A1"),
        raw(patient_id=other, appointment_id="A1"),
    ]
    assert outcomes(*rows) == ["INV_ID_CONFLICT"] * 2


def test_linked_duplicates_become_one_set() -> None:
    first = raw(patient_id="123456", appointment_id="A1")
    second = raw(patient_id="123456", appointment_id="A2")  # same hour as the first
    third = raw(patient_id="123456", appointment_id="A2", **{REGISTERED: ""})  # shares A2
    records = sort_records([first, second, third], POLICY)
    assert [r.group for r in records] == ["counted", "duplicate", "duplicate"]
    assert {r.duplicate_of for r in records[1:]} == {first["record_id"]}


# --- The rules file decides the numbers --------------------------------------------------


def test_a_changed_number_in_the_rules_changes_the_answer() -> None:
    document = rules_with()
    rule(document, "CLS-15")["evaluation"]["when"]["right"]["value"] = 10
    assert sort_records([raw()], Policy(document))[0].rule_id == "CLS-15"


def test_two_rows_with_one_record_id_are_refused() -> None:
    row = raw()
    with pytest.raises(ValueError, match="same record_id"):
        sort_records([row, row], POLICY)
