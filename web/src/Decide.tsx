import { useState } from "react";
import { api, type Report } from "./api";
import { withoutEmpty } from "./ReportText";

type Props = {
  id: string;
  draftHash: string;
  blocked: boolean;
  canSendBack: boolean;
  edited: Report | null;
  onEdit: (on: boolean) => void;
  onDone: () => Promise<void>;
  report: (problem: unknown) => string;
};

export function Decide(props: Props) {
  const { id, draftHash, blocked, canSendBack, edited, onEdit, onDone, report } = props;
  const [rejecting, setRejecting] = useState<"" | "again" | "final">("");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const send = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await action();
      await onDone();
    } catch (problem) {
      setError(report(problem));
    } finally {
      setBusy(false);
    }
  };
  const approve = () =>
    send(() => api.approve(id, draftHash, edited ? withoutEmpty(edited) : null));
  const reject = () => send(() => api.reject(id, draftHash, notes, rejecting === "final"));

  return (
    <section className="decide" aria-label="Your decision">
      {error && <p role="alert">{error}</p>}
      {rejecting ? (
        <>
          <label htmlFor="notes">
            {rejecting === "final"
              ? "Why are you rejecting this analysis?"
              : "What should the next draft do differently?"}
          </label>
          <textarea
            id="notes"
            rows={3}
            maxLength={1000}
            value={notes}
            onChange={(event) => setNotes(event.target.value)}
          />
          <div className="buttons">
            <button
              className={rejecting === "final" ? "danger" : ""}
              disabled={busy || !notes.trim()}
              onClick={reject}
            >
              {rejecting === "final" ? "Reject for good" : "Send back"}
            </button>
            <button className="quiet" onClick={() => setRejecting("")}>
              Cancel
            </button>
          </div>
        </>
      ) : (
        <>
          {blocked && !edited && (
            <p>This draft has errors. Edit the text to fix them, or send it back.</p>
          )}
          {edited && <p>Clear a point to leave it out. The sources stay as they are.</p>}
          <div className="buttons">
            <button disabled={busy || (blocked && !edited)} onClick={approve}>
              {edited ? "Approve edited report" : "Approve report"}
            </button>
            <button className="quiet" disabled={busy} onClick={() => onEdit(!edited)}>
              {edited ? "Discard edits" : "Edit"}
            </button>
            {!edited && canSendBack && (
              <button className="quiet" disabled={busy} onClick={() => setRejecting("again")}>
                Send back with notes
              </button>
            )}
            {!edited && (
              <button className="quiet" disabled={busy} onClick={() => setRejecting("final")}>
                Reject for good
              </button>
            )}
          </div>
          {!canSendBack && <p className="hint">This is the last draft, so it can't be sent back.</p>}
        </>
      )}
    </section>
  );
}
