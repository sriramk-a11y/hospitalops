import { useEffect, useRef } from "react";
import type { Evidence } from "./api";
import { resultLabel } from "./labels";

type Props = { evidence: Evidence; selected: string | null; onSelect: (id: string) => void };

/** Everything the draft may cite. Choosing a source in the text opens it here. */
export function EvidencePanel({ evidence, selected, onSelect }: Props) {
  const open = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    open.current?.scrollIntoView?.({ block: "nearest" });
  }, [selected]);

  const item = (id: string, title: string, body: React.ReactNode) => (
    <details key={id} open={selected === id} ref={selected === id ? open : null}>
      <summary
        onClick={(event) => {
          event.preventDefault(); // the selection decides what is open, not the browser
          onSelect(selected === id ? "" : id);
        }}
      >
        {title}
      </summary>
      {body}
    </details>
  );
  return (
    <aside className="evidence" aria-label="Evidence">
      <h2>Evidence</h2>
      {evidence.ledger?.map((result) =>
        item(
          result.call_id,
          resultLabel(result),
          <>
            {result.error && <p className="note">No data: {result.error}</p>}
            {!result.error && isComparison(result.output) ? (
              <Comparison output={result.output} />
            ) : (
              <>
                <Value value={result.arguments} />
                {!result.error && <Value value={result.output} />}
              </>
            )}
          </>,
        ),
      )}
      {evidence.passages?.map((passage) =>
        item(
          passage.chunk_id,
          `${passage.source_id}, ${passage.section}`,
          <>
            <p>
              <strong>{passage.title}</strong>
            </p>
            <p className="passage">{passage.content}</p>
          </>,
        ),
      )}
    </aside>
  );
}

const words = (key: string) => key.replaceAll("_", " ");
const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

type Comparable = { a: Record<string, unknown>; b: Record<string, unknown> };
const isComparison = (value: unknown): value is Comparable =>
  isObject(value) && isObject(value.a) && isObject(value.b);

/** Two periods side by side, so the reader can compare without scrolling. */
function Comparison({ output }: { output: Comparable }) {
  const { a, b, ...rest } = output;
  const period = (side: Record<string, unknown>) => `${String(side.start)} to ${String(side.end)}`;
  const rows = Object.keys(a).filter((key) => !["start", "end", "kpi", "department"].includes(key));
  return (
    <>
      <table>
        <thead>
          <tr>
            <td />
            <th>{period(a)}</th>
            <th>{period(b)}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((key) => (
            <tr key={key}>
              <th scope="row">{words(key)}</th>
              <td>
                <Value value={a[key]} />
              </td>
              <td>
                <Value value={b[key]} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <Value value={rest} />
    </>
  );
}

/** Any JSON as text and tables. */
function Value({ value }: { value: unknown }): React.ReactNode {
  if (Array.isArray(value)) {
    if (value.length === 0) return "none";
    if (!value.every(isObject)) return value.map(String).join(", ");
    const columns = Object.keys(value[0]!);
    return (
      <table>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column}>{words(column)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {value.map((row, index) => (
            <tr key={index}>
              {columns.map((column) => (
                <td key={column}>
                  <Value value={row[column]} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    );
  }
  if (isObject(value))
    return (
      <dl>
        {Object.entries(value).map(([key, inner]) => (
          <div key={key}>
            <dt>{words(key)}</dt>
            <dd>
              <Value value={inner} />
            </dd>
          </div>
        ))}
      </dl>
    );
  // Three decimals are enough to check a sentence, and long tails hide the number.
  if (typeof value === "number") return String(Number(value.toFixed(3)));
  return value === null || value === undefined ? "none" : String(value);
}
