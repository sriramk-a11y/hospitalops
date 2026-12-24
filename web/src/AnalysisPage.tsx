import { useCallback, useEffect, useState } from "react";
import { api, type AuditEntry, type Detail, type Report, type User } from "./api";
import { Status } from "./Analyses";
import { Decide } from "./Decide";
import { EvidencePanel } from "./EvidencePanel";
import { ACTION, isActive, STEP, when } from "./labels";
import { type StepRow, useProgress } from "./progress";
import { ReportText } from "./ReportText";

type Props = { id: string; user: User; report: (problem: unknown) => string };

export function AnalysisPage({ id, user, report }: Props) {
  const [detail, setDetail] = useState<Detail>();
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [edited, setEdited] = useState<Report | null>(null);
  const [showDraft, setShowDraft] = useState(false);

  const load = useCallback(async () => {
    try {
      setDetail(await api.get(id));
      setError("");
    } catch (problem) {
      setError(report(problem));
    }
  }, [id, report]);
  useEffect(() => void load(), [load]);

  const active = detail !== undefined && isActive(detail.status);
  const steps = useProgress(id, active, load);

  if (!detail) return <div className="page">{error ? <p role="alert">{error}</p> : <p>Loading</p>}</div>;

  const waiting = detail.status === "awaiting_review";
  const approved = detail.report;
  const wasEdited = approved && approved.report_hash !== approved.draft_hash;
  const text = edited ?? (approved && !showDraft ? approved.report : detail.draft);
  const afterDecision = async () => {
    setEdited(null);
    setSelected(null);
    await load();
  };
  const retry = () =>
    api.retry(id).then(load, (problem: unknown) => setError(report(problem)));

  return (
    <div className="page">
      <h1 className="question">{detail.question}</h1>
      <p className="facts">
        <Status status={detail.status} />
        <span>
          Asked by {detail.asked_by}, {when(detail.created_at)}
        </span>
        {detail.review_round > 1 && <span>Draft {detail.review_round}</span>}
      </p>
      {error && <p role="alert">{error}</p>}
      {active && <Steps rows={steps} queued={detail.status === "queued"} />}
      {!active && !waiting && !approved && detail.reason && (
        <p className="outcome">{detail.reason}</p>
      )}
      {detail.status === "stopped" && user.role === "analyst" && (
        <button onClick={retry}>Try again</button>
      )}
      {approved && (
        <div className="outcome approved">
          <p>
            Approved by {approved.approved_by}, {when(approved.approved_at)}.
            {wasEdited && " The reviewer edited the draft."}
          </p>
          <p className="downloads">
            <a href={api.reportUrl(id, "markdown")}>Download as Markdown</a>
            <a href={api.reportUrl(id, "csv")}>Download as CSV</a>
            <button className="link" onClick={() => window.print()}>
              Print
            </button>
            {wasEdited && (
              <button className="link" onClick={() => setShowDraft(!showDraft)}>
                {showDraft ? "Show the approved report" : "Show the original draft"}
              </button>
            )}
          </p>
        </div>
      )}
      {text && !active && (
        <div className="desk">
          <div>
            <ReportText
              text={text}
              evidence={detail.evidence}
              problems={approved && !showDraft ? [] : detail.problems}
              selected={selected}
              onSelect={setSelected}
              onEdit={edited ? setEdited : null}
            />
            {waiting && user.role === "reviewer" && detail.draft && detail.draft_hash && (
              <Decide
                id={id}
                draftHash={detail.draft_hash}
                blocked={detail.problems.some((problem) => problem.blocks_approval)}
                canSendBack={detail.review_round < detail.max_review_rounds}
                edited={edited}
                onEdit={(on) => setEdited(on ? detail.draft : null)}
                onDone={afterDecision}
                report={report}
              />
            )}
            {waiting && user.role === "analyst" && (
              <p className="hint">A reviewer has to approve this draft before you can use it.</p>
            )}
          </div>
          <EvidencePanel evidence={detail.evidence} selected={selected} onSelect={setSelected} />
        </div>
      )}
      {user.role === "reviewer" && <History id={id} version={detail.updated_at} />}
    </div>
  );
}

function Steps({ rows, queued }: { rows: StepRow[]; queued: boolean }) {
  if (rows.length === 0)
    return <p className="hint">{queued ? "Waiting for its turn. One analysis runs at a time." : "Starting"}</p>;
  return (
    <ol className="steps" aria-live="polite">
      {rows.map((row, index) => (
        <li key={index} className={row.done === row.started ? "done" : "now"}>
          {STEP[row.step] ?? row.step}
          {row.started > 1 && ` (${row.done} of ${row.started})`}
        </li>
      ))}
    </ol>
  );
}

function History({ id, version }: { id: string; version: string }) {
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  useEffect(() => {
    api.audit(id).then(setEntries, () => setEntries([]));
  }, [id, version]);
  if (entries.length === 0) return null;
  return (
    <section className="history">
      <h2>History</h2>
      <ul>
        {entries.map((entry, index) => (
          <li key={index}>
            <time dateTime={entry.at}>{when(entry.at)}</time>{" "}
            {entry.actor === "system" ? "The system" : entry.actor}{" "}
            {ACTION[entry.action] ?? `ended the run (${entry.action})`}
            {typeof entry.details.notes === "string" && entry.details.notes && (
              <q>{entry.details.notes}</q>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
