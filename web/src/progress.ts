import { useEffect, useState } from "react";
import { api } from "./api";

export type StepEvent = { step: string; finished: boolean };
export type StepRow = { step: string; started: number; done: number };

/** Turn start and finish events into rows. Data calls run side by side, so they share one. */
export function addStep(rows: StepRow[], { step, finished }: StepEvent): StepRow[] {
  const next = rows.map((row) => ({ ...row }));
  if (finished) {
    const open = next.find((row) => row.step === step && row.done < row.started);
    if (open) open.done += 1;
    return next;
  }
  const open = next.findLast((row) => row.step === step);
  // A second draft is a new row. A second data call joins the row already there.
  if (open && step === "run_tool") open.started += 1;
  else next.push({ step, started: 1, done: 0 });
  return next;
}

/** Follow a run's steps while it is active, then call onEnd once. */
export function useProgress(id: string, active: boolean, onEnd: () => void): StepRow[] {
  const [rows, setRows] = useState<StepRow[]>([]);
  useEffect(() => {
    if (!active) return;
    const source = new EventSource(api.eventsUrl(id));
    const end = () => {
      source.close();
      onEnd();
    };
    // The server sends every step again after a reconnect, so start from nothing.
    source.onopen = () => setRows([]);
    source.addEventListener("step", (event) => {
      const data = JSON.parse((event as MessageEvent<string>).data) as StepEvent;
      setRows((current) => addStep(current, data));
    });
    source.addEventListener("ended", end);
    source.onerror = () => {
      // The browser reconnects by itself, unless the server refused, as after signing out.
      if (source.readyState === EventSource.CLOSED) end();
    };
    return () => source.close();
  }, [id, active, onEnd]);
  return rows;
}
