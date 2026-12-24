# Data dictionary: OPD waiting-time policy package

**Synthetic demonstration data.** The hospital, people, patients and records are fictional. Nothing here is an approved clinical or regulatory policy.

- Period: 1 June to 30 November 2026
- Extract cut-off, also used as "today" for overdue checks: **15 December 2026**
- Policy in force for the whole period: SOP/OPS/OPD/004 version 3.0
- Time zone: Asia/Kolkata. The files carry no offset.
- Encoding: UTF-8, comma separated, header row, empty string for missing values

The patient file covers one monitored consulting stream per department (SOP clause 3.4), not the hospital's full OPD volume.

## Files

| File | Contents | Show in the hospital demo? |
|---|---|---|
| `Hospital_OPD_Waiting_Time_SOP.pdf` | The policy | Yes |
| `Hospital_OPD_Policy_Rules.json` | The policy as rules, with the clause, page and full source text for each | Yes |
| `Hospital_OPD_Policy_Schema.json` | JSON Schema (draft 2020-12) for the rules file | Yes |
| `Patient_Registration_Consultation_Data.csv` | 4,575 visit records | Yes |
| `Corrective_Action_Records.csv` | 19 actions | Yes |
| `Department_Monthly_Summary.csv` | 34 rows: 5 departments x 6 months, plus 4 rows for unresolved departments | Use it to check your engine, not as its input |
| `Data_Quality_Report.pdf` | The defects placed in the data | No, development only |
| `Ground_Truth_Validation.pdf` | Correct answers and 22 test questions | No, development only |
| `supporting/Ground_Truth_Record_Classification.csv` | Expected class of every record | No, development only |
| `supporting/verify_package.py` | Recalculates everything from the raw files and the JSON rules | No, development only |

Keep the development-only files out of any search index the application can reach.

## Patient_Registration_Consultation_Data.csv

One row per record received, including duplicates.

| Column | Meaning | Notes |
|---|---|---|
| `record_id` | Row number in the extract, `R000001` onwards | Unique. **Added to the brief** because appointment identifiers are deliberately duplicated |
| `patient_id` | Pseudonymised patient identifier | Written differently by each source. Compare on the six digits (clause 7.4.1) |
| `appointment_id` | Appointment or visit identifier: `APT` booked, `WLK` walk-in, `EMR` emergency | Ignore punctuation and case. The prefix is a hint only and no rule uses it |
| `department` | Department as entered | Resolve with SOP Appendix B. Some entries cannot be resolved |
| `registration_timestamp` | Registration completed | Blank for cancelled and no-show visits |
| `appointment_timestamp` | Appointment time | Blank for walk-in and emergency visits |
| `consultation_start_timestamp` | Consultant starts the assessment | End of waiting time |
| `consultation_end_timestamp` | Consultation ends | Not needed for waiting time |
| `patient_category` | General, Senior Citizen, TPA/Insurance, Corporate, Staff | Some blanks |
| `visit_type` | New Appointment, Follow-up Appointment, Walk-in, Emergency | Some booked patients are entered as Walk-in |
| `consultation_status` | Final status | Spellings vary; see `status_vocabulary` in the JSON |
| `delay_reason` | Free text entered by staff | NA, N/A, -, NIL, others and . count as blank |
| `consultant_code` | Pseudonymous consultant code | **Added to the brief** |
| `data_source` | Source system | Decides the timestamp format, below |
| `record_creation_timestamp` | When the record was created in the register | More than 24 hours after consultation start makes it a retrospective entry |

### Timestamp formats

The format depends on `data_source`. Never guess it from the value: `06/07/2026` is 6 July from the kiosk and 7 June from the call centre.

| `data_source` | Format | Example (6 July 2026, 14:05) |
|---|---|---|
| `HIS_CORE` | YYYY-MM-DD HH:MM:SS | 2026-07-06 14:05:12 |
| `KIOSK` | DD/MM/YYYY HH:MM | 06/07/2026 14:05 |
| `TELE_BOOKING` | MM/DD/YYYY HH:MM AM/PM | 07/06/2026 02:05 PM |
| `MANUAL_DOWNTIME_FORM` | DD-Mon-YYYY HH:MM AM/PM | 06-Jul-2026 02:05 PM |
| `LEGACY_OPD` | DD-MM-YYYY HH:MM | 06-07-2026 14:05 |

## Corrective_Action_Records.csv

All dates are DD-MM-YYYY. A blank means that nothing is on record. It does not prove that the step was not done.

| Column | Meaning |
|---|---|
| `action_id` | Action number |
| `action_type` | Corrective or Preventive (**added**) |
| `related_department` | Department as entered; resolve with Appendix B |
| `related_policy_violation` | `V-YYYYMM-DEPT-KPInn`. Blank for preventive actions. One reference points to a violation that did not occur |
| `severity` | MINOR, MAJOR or CRITICAL (**added**; needed for deadlines and approvals) |
| `date_identified` | Date entered in the register |
| `plan_approved_by_role` | Who approved the plan (**added**) |
| `responsible_role` | Who carries out the action |
| `date_acknowledged` | Date the responsible person accepted it |
| `date_started` | Date work started (**added**; without it, "were actions initiated?" has no answer) |
| `corrective_action_description` | What is to be done |
| `target_completion_date`, `actual_completion_date` | Due date and completion date |
| `current_status` | Open, In Progress, Completed, Closed |
| `verification_status` | Not Done, Pending, Verified |
| `verification_evidence_reference` | Valid form is `QA/EV/YYYY/NNN` |
| `verified_by_role`, `verification_date` | Who verified and when (**added**) |
| `closure_approval` | Approved, Pending or blank |
| `closure_approved_by_role`, `closure_approval_date` | Who approved closure and when (**added**) |

## Department_Monthly_Summary.csv

| Column | Definition |
|---|---|
| `month`, `department_code`, `department` | Calendar month (clause 7.6.2) and department. `UNASSIGNED` holds records whose department cannot be resolved |
| `total_registrations` | All records received, before removing duplicates, including cancelled and no-show |
| `duplicate_records` | Copies removed; the retained record is not counted here |
| `excluded_emergency`, `excluded_cancelled_noshow`, `excluded_lwbs` | Valid records left out under an exception |
| `excluded_consultations` | Sum of the three above |
| `missing_timestamps` | Invalid because a mandatory timestamp is missing. A missing end time is not counted |
| `other_invalid_records` | Invalid for any other reason |
| `invalid_records` | `missing_timestamps` + `other_invalid_records` |
| `eligible_consultations` | The compliance denominator |
| `consultations_within_target`, `consultations_exceeding_target` | Add up to `eligible_consultations` |
| `compliance_percentage` | Within / eligible x 100 (KPI-01) |
| `data_completeness_percentage` | Eligible / (eligible + invalid) x 100 (KPI-04) |
| `prolonged_waits_over_90_min`, `prolonged_wait_percentage` | KPI-02 |
| `lwbs_percentage` | LWBS / (LWBS + eligible) x 100 (KPI-03) |
| `delay_reason_documented_percentage` | KPI-05. Blank when fewer than 10 consultations exceed the target |
| `duplicate_percentage` | KPI-06 |
| `compliance_result` | COMPLIANT, VIOLATION, INDETERMINATE, INSUFFICIENT_DATA or NOT_EVALUATED |
| `severity` | Severity of the KPI-01 violation |
| `number_of_policy_violations`, `policy_violation_ids` | Breaches of KPI-01, KPI-02 and KPI-03 only |
| `data_quality_breach_ids`, `documentation_breach_ids` | Breaches of KPI-04 and KPI-06, and of KPI-05. Not waiting-time violations |

Check: `total_registrations = duplicate_records + excluded_consultations + invalid_records + eligible_consultations`.

Percentages are rounded to one decimal place, half up. Thresholds are applied before rounding.

`compliance_percentage` is filled in even when the result is INDETERMINATE. Never show it without the result.

## Hospital_OPD_Policy_Rules.json

`execution_status` tells the engine what it may do with a rule:

| Value | Rules | What the engine must do |
|---|---|---|
| `EXECUTABLE` | 60 | Evaluate it |
| `HUMAN_INTERPRETATION_REQUIRED` | 6 | Return "needs human review". The schema rejects any evaluation logic on these |
| `DATA_NOT_AVAILABLE` | 6 | Return "not evaluable", naming the missing data |

- `source_refs` gives the clause, physical PDF page and full clause text.
- `clause_coverage` lists all 96 numbered clauses and either the rules made from each or the reason there is none. Use it to score automatic extraction.
- `condition_language` describes the small condition format. A comparison with a missing value is false.

Record classes are `ELIGIBLE`, `DUPLICATE`, `EXC_*` (excluded) and `INV_*` (invalid). A record gets the first class that applies, in the order given by `evaluation.order`, after de-duplication.

## supporting/Ground_Truth_Record_Classification.csv

`record_id`, `department_code`, `service_month`, `expected_outcome`, `duplicate_of`, then `booking_class`, `waiting_minutes`, `target_minutes` and `within_target` for eligible records, and `flags` for defects that do not affect eligibility.

## Checking the package

```
pip install jsonschema pypdf
python3 supporting/verify_package.py
```

Every line should start with PASS.
