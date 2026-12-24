"""Plain-code checks at both ends of the workflow.

The input guard refuses questions the workflow must not answer. The report checks are the
Verifier's first stage: cited ids must exist, every number must match the evidence, a rise
must not be reported as a fall, and a possible cause must not be stated as a fact.
"""

import re
from collections.abc import Iterator
from typing import Any

from hospitalops.graph.schemas import Claim, Report
from hospitalops.graph.state import Passage, Problem, ProblemKind, ToolResult

MAX_QUESTION_CHARS = 500
PERSONAL = re.compile(
    r"\b(phone|telephone|mobile|address|e-?mail|date of birth|birthday|nhs number|"
    r"mrn|medical record|contact details|home)\b.{0,40}\b(patient|person|nurse|doctor|"
    r"clinician|staff)|\b(patient|person|nurse|doctor|clinician)s?\b.{0,40}\b(phone|"
    r"telephone|mobile|address|e-?mail|date of birth|nhs number|contact details|name)\b",
    re.IGNORECASE,
)


def refusal(question: str) -> str | None:
    """Why the question is refused before any model sees it, or None."""
    text = question.strip()
    if len(text) < 5:
        return "The question is empty or too short."
    if len(text) > MAX_QUESTION_CHARS:
        return f"The question is longer than {MAX_QUESTION_CHARS} characters."
    if PERSONAL.search(text):
        return (
            "The question asks for details about an individual. HospitalOps answers "
            "questions about departments and policies only."
        )
    return None


NUMBER = re.compile(r"(?<![\w.-])-?\d+(?:,\d{3})*(?:\.\d+)?(?![\w-])")
# Dates, years and evidence ids hold digits that are not quantities.
NOT_QUANTITIES = re.compile(r"\d{4}-\d{2}-\d{2}|\b20\d\d\b|T-[0-9a-f]{8}|POL-\d{3}(?:#\d+)?")
# Statements of fact must match their evidence. Recommendations are proposals, so a
# target such as "within 7 days" is allowed there.
CHECKED_SECTIONS = ("findings", "hypotheses", "policy_points")


def numbers_in(text: str) -> Iterator[tuple[float, int]]:
    """Each number in the text with its decimal places, skipping dates and ids."""
    for match in NUMBER.finditer(NOT_QUANTITIES.sub(" ", text)):
        token = match.group().replace(",", "")
        decimals = len(token.split(".")[1]) if "." in token else 0
        yield float(token), decimals


def leaves(value: Any) -> Iterator[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        yield float(value)
    elif isinstance(value, list):
        for item in value:
            yield from leaves(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from leaves(item)


def matches(number: float, decimals: int, sources: list[float]) -> bool:
    """True when some source rounds to the number, or is within 0.5% of it."""
    tolerance = 0.5 * 10**-decimals
    for source in sources:
        for candidate in (source, abs(source)):
            if abs(candidate - abs(number)) <= tolerance + 1e-9:
                return True
            if candidate and abs(candidate - abs(number)) / abs(candidate) <= 0.005:
                return True
    return False


def claims(report: Report) -> Iterator[tuple[str, int, Claim]]:
    """Every claim, with its section and its place in that section."""
    for section in ("findings", "hypotheses", "policy_points", "recommendations"):
        for index, claim in enumerate(getattr(report, section)):
            yield section, index, claim


# Verbs of change only. "Lower than" compares two things without saying which came first.
RISE = re.compile(
    r"\b(rose|rises?|risen|rising|increas(?:e|es|ed|ing)|grew|grows?|grown|climb(?:s|ed)|"
    r"jump(?:s|ed)|(?:went|gone|go|goes) up|up (?:by )?(?=[\d+-]))",
    re.IGNORECASE,
)
FALL = re.compile(
    r"\b(fell|falls?|fallen|falling|decreas(?:e|es|ed|ing)|drop(?:s|ped)?|declin(?:e|es|ed|ing)|"
    r"shrank|(?:went|gone|go|goes) down|down (?:by )?(?=[\d+-]))",
    re.IGNORECASE,
)
DENIAL = re.compile(r"\b(not|no|never|neither|cannot)\b|n't\b", re.IGNORECASE)
FROM_TO = re.compile(r"\bfrom (-?\d[\d,]*(?:\.\d+)?)\D{0,20}? to (-?\d[\d,]*(?:\.\d+)?)")
SENTENCES = re.compile(r"(?<=[.!?])\s+")
CLAUSES = re.compile(r"(?<=[.!?;:,])\s+|\s(?:while|whereas|but|although|and)\s")
CHANGES = ("change", "change_percent")

CAUSE = re.compile(
    r"\b(caus(?:e|es|ed|ing)|due to|because|led to|leads to|result(?:s|ed) in|result of|"
    r"driven by|drove|attributable to|owing to|responsible for|thanks to)\b",
    re.IGNORECASE,
)
HEDGE = re.compile(
    r"\b(may|might|could|possibl[ey]|likely|potential(?:ly)?|suggests?|consistent with|"
    r"appears?|seems?|unclear|whether|hypothes[ie]s|associated)\b",
    re.IGNORECASE,
)


def signed_changes(output: Any) -> list[float]:
    """The change and change_percent of a compare_periods result."""
    if not isinstance(output, dict):
        return []
    return [float(v) for k in CHANGES if isinstance(v := output.get(k), int | float)]


def wrong_direction(text: str, outputs: list[Any]) -> str | None:
    """The clause that reports a rise as a fall or the reverse, or None.

    Only clear cases count. A clause that mentions both directions, or denies one, is left
    to the judge, and so is a number that could also be something other than a change.
    """
    changes = [v for output in outputs for v in signed_changes(output)]
    others = [
        v
        for output in outputs
        for v in leaves(
            {k: v for k, v in output.items() if k not in CHANGES}
            if isinstance(output, dict)
            else output
        )
    ]
    for clause in CLAUSES.split(text):
        rise, fall = bool(RISE.search(clause)), bool(FALL.search(clause))
        if (rise and fall) or DENIAL.search(clause):
            continue
        if (rise or fall) and (pair := FROM_TO.search(clause)):
            first, last = (float(number.replace(",", "")) for number in pair.groups())
            if first != last and (last > first) != rise:
                return clause.strip()
        for number, decimals in numbers_in(clause):
            if not (rise or fall or number < 0) or matches(number, decimals, others):
                continue
            found = [c for c in changes if matches(number, decimals, [c])]
            if found and all((change > 0) != rise for change in found):
                return clause.strip()
    return None


def states_a_cause(text: str) -> str | None:
    """The first sentence that states a cause as a fact, or None."""
    for sentence in SENTENCES.split(text):
        if CAUSE.search(sentence) and not HEDGE.search(sentence) and not DENIAL.search(sentence):
            return sentence.strip()
    return None


def check_report(
    report: Report, results: list[ToolResult], passages: list[Passage]
) -> list[Problem]:
    """Problems in the draft, in plain words. An empty list means it passed."""
    outputs = {r.call_id: r.output for r in results if r.error is None}
    data_ids = set(outputs)
    # A policy point may quote a number from its passage, such as a 20 minute standard.
    outputs |= {p.chunk_id: [n for n, _ in numbers_in(p.content)] for p in passages}
    problems: list[Problem] = []

    def add(kind: ProblemKind, text: str, section: str = "", index: int = 0) -> None:
        problems.append(Problem(kind=kind, text=text, section=section, index=index))

    def check_text(text: str, evidence: list[str], section: str, index: int = 0) -> None:
        cited = [outputs[e] for e in dict.fromkeys(evidence) if e in outputs]
        numbers = [v for output in cited for v in leaves(output)]
        for number, decimals in numbers_in(text):
            if not matches(number, decimals, numbers):
                add(
                    ProblemKind.NUMBER,
                    f"has the number {number:g}, not found in its evidence",
                    section,
                    index,
                )
        if clause := wrong_direction(text, cited):
            add(
                ProblemKind.DIRECTION,
                f"gets the direction of a change wrong: {clause!r}",
                section,
                index,
            )
        if section != "policy_points" and (sentence := states_a_cause(text)):
            add(ProblemKind.CAUSAL, f"states a cause as a fact: {sentence!r}", section, index)

    if not report.findings and data_ids:
        add(ProblemKind.NO_FINDINGS, "The report has no findings.")
    # The summary has no citations of its own, so it may use what the rest of the report cites.
    check_text(report.summary, [e for _, _, c in claims(report) for e in c.evidence], "summary")
    for section, index, claim in claims(report):
        if unknown := [e for e in claim.evidence if e not in outputs]:
            add(
                ProblemKind.UNKNOWN_ID,
                f"cites ids that do not exist: {', '.join(unknown)}",
                section,
                index,
            )
        if section == "findings" and not any(e in data_ids for e in claim.evidence):
            add(ProblemKind.UNCITED, "cites no tool result", section, index)
        if section == "policy_points" and not claim.evidence:
            add(ProblemKind.UNCITED, "cites no policy passage", section, index)
        if section == "hypotheses" and not claim.evidence:
            add(ProblemKind.UNCITED, "cites no evidence", section, index)
        if section in CHECKED_SECTIONS:
            check_text(claim.text, claim.evidence, section, index)
    return problems


def describe(problem: Problem, report: Report) -> str:
    """The problem with the words it is about, for the Writer and the command line."""
    if not problem.section:
        return problem.text
    if problem.section == "summary":
        return f"summary: {problem.text}"
    claim: Claim = getattr(report, problem.section)[problem.index]
    return f"{problem.section} {problem.index + 1} ({claim.text[:60]!r}): {problem.text}"
