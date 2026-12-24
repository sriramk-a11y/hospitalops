import { type FormEvent, useCallback, useEffect, useState } from "react";
import { api, type Summary, type User } from "./api";
import { STATUS, when } from "./labels";

const EXAMPLES = [
  "Why did Orthopaedics waits go up in November?",
  "Which department has the highest no-show rate, and what does the policy say?",
  "When is the Emergency Department busiest?",
];
const REFRESH_MS = 5000;

type Props = { user: User; report: (problem: unknown) => string };

export function Analyses({ user, report }: Props) {
  const [rows, setRows] = useState<Summary[]>();
  const [error, setError] = useState("");

  const load = useCallback(
    () =>
      api.list().then(
        (found) => {
          setRows(found);
          setError("");
        },
        (problem: unknown) => setError(report(problem)),
      ),
    [report],
  );
  useEffect(() => {
    void load();
    const timer = setInterval(() => {
      if (!document.hidden) void load();
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  const reviewer = user.role === "reviewer";
  const waiting = rows?.filter((row) => row.status === "awaiting_review") ?? [];
  const others = rows?.filter((row) => row.status !== "awaiting_review") ?? [];
  return (
    <div className="page">
      {!reviewer && <Ask report={report} />}
      {error && <p role="alert">{error}</p>}
      {reviewer ? (
        <>
          <h1>Ready for review</h1>
          {rows && <Table rows={waiting} who empty="Nothing is waiting for you." />}
          {others.length > 0 && (
            <>
              <h2>Everything else</h2>
              <Table rows={others} who empty="" />
            </>
          )}
        </>
      ) : (
        <>
          <h2>Your analyses</h2>
          {rows && <Table rows={rows} empty="Your questions will be listed here." />}
        </>
      )}
    </div>
  );
}

function Ask({ report }: { report: Props["report"] }) {
  const [question, setQuestion] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ask = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      const created = await api.ask(question);
      window.location.hash = `#/analyses/${created.id}`;
    } catch (problem) {
      setError(report(problem));
      setBusy(false);
    }
  };
  return (
    <form className="ask" onSubmit={ask}>
      <h1>
        <label htmlFor="question">What do you want to know?</label>
      </h1>
      <textarea
        id="question"
        rows={2}
        maxLength={500}
        required
        value={question}
        onChange={(event) => setQuestion(event.target.value)}
      />
      <button disabled={busy || !question.trim()}>Ask</button>
      <p className="hint">The data covers September to November 2026. For example:</p>
      <ul className="examples">
        {EXAMPLES.map((example) => (
          <li key={example}>
            <button type="button" className="link" onClick={() => setQuestion(example)}>
              {example}
            </button>
          </li>
        ))}
      </ul>
      {error && <p role="alert">{error}</p>}
    </form>
  );
}

function Table({ rows, who, empty }: { rows: Summary[]; who?: boolean; empty: string }) {
  if (rows.length === 0) return <p className="hint">{empty}</p>;
  return (
    <table className="analyses">
      <thead>
        <tr>
          <th>Question</th>
          <th>Status</th>
          {who && <th>Asked by</th>}
          <th>Asked</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.id}>
            <td>
              <a href={`#/analyses/${row.id}`}>{row.question}</a>
            </td>
            <td>
              <Status status={row.status} />
            </td>
            {who && <td>{row.asked_by}</td>}
            <td>{when(row.created_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export const Status = ({ status }: { status: Summary["status"] }) => (
  <span className={`status ${status}`}>{STATUS[status]}</span>
);
