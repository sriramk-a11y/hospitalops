import type { Claim, Evidence, Problem, Report } from "./api";
import { evidenceLabel } from "./labels";

export const SECTIONS = [
  ["findings", "Findings"],
  ["hypotheses", "Possible factors, not proven causes"],
  ["policy_points", "What the policies say"],
  ["recommendations", "Recommendations"],
] as const;

type Props = {
  text: Report;
  evidence: Evidence;
  problems: Problem[];
  selected: string | null;
  onSelect: (id: string) => void;
  /** Set while the reviewer is editing. */
  onEdit: ((text: Report) => void) | null;
};

export function ReportText({ text, evidence, problems, selected, onSelect, onEdit }: Props) {
  const at = (section: string, index = 0) =>
    problems.filter((problem) => problem.section === section && problem.index === index);
  const general = problems.filter((problem) => !problem.section);

  return (
    <article className="report">
      <Notes problems={general} />
      <div className="claim">
        <Words
          label="Summary"
          className="summary"
          value={text.summary}
          onChange={onEdit && ((summary) => onEdit({ ...text, summary }))}
        />
        <Notes problems={at("summary")} />
      </div>
      {SECTIONS.map(([name, title]) => {
        const claims = text[name];
        if (claims.length === 0) return null;
        const change = (index: number, words: string) =>
          onEdit?.({
            ...text,
            [name]: claims.map((claim, i) => (i === index ? { ...claim, text: words } : claim)),
          });
        return (
          <section key={name}>
            <h2>{title}</h2>
            <ul>
              {claims.map((claim: Claim, index) => (
                <li key={index} className="claim">
                  <Words
                    label={`${title} ${index + 1}`}
                    value={claim.text}
                    onChange={onEdit && ((words) => change(index, words))}
                  />
                  <span className="sources">
                    {claim.evidence.map((id) => (
                      <button
                        key={id}
                        className="source"
                        aria-pressed={selected === id}
                        onClick={() => onSelect(id)}
                      >
                        {evidenceLabel(id, evidence)}
                      </button>
                    ))}
                  </span>
                  <Notes problems={at(name, index)} />
                </li>
              ))}
            </ul>
          </section>
        );
      })}
      {text.limitations.length > 0 && (
        <section>
          <h2>Limitations</h2>
          <ul>
            {text.limitations.map((limit, index) => (
              <li key={index} className="claim">
                <Words
                  label={`Limitation ${index + 1}`}
                  value={limit}
                  onChange={
                    onEdit &&
                    ((words) =>
                      onEdit({
                        ...text,
                        limitations: text.limitations.map((old, i) => (i === index ? words : old)),
                      }))
                  }
                />
              </li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}

type WordsProps = {
  label: string;
  value: string;
  className?: string;
  onChange: ((value: string) => void) | null;
};

/** Always plain text: React escapes it, so a draft can't put HTML in the page. */
function Words({ label, value, className, onChange }: WordsProps) {
  if (!onChange) return <p className={className}>{value}</p>;
  return (
    <textarea
      aria-label={label}
      className={className}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

/** An empty point in the edited text means "leave it out". */
export function withoutEmpty(text: Report): Report {
  const kept = (claims: Claim[]) => claims.filter((claim) => claim.text.trim());
  return {
    ...text,
    findings: kept(text.findings),
    hypotheses: kept(text.hypotheses),
    policy_points: kept(text.policy_points),
    recommendations: kept(text.recommendations),
    limitations: text.limitations.filter((limit) => limit.trim()),
  };
}

function Notes({ problems }: { problems: Problem[] }) {
  return problems.map((problem, index) => (
    <p key={index} className={problem.blocks_approval ? "note error" : "note"}>
      <strong>{problem.blocks_approval ? "Error:" : "Check:"}</strong>{" "}
      {problem.section ? `This ${problem.text}` : problem.text}
    </p>
  ));
}
