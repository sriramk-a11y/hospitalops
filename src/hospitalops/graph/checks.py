"""Plain-code checks at both ends of the workflow.

The input guard refuses questions the workflow must not answer. The report checks are a
first, simple version of Milestone 4's Verifier: cited ids must exist, and every number
in a finding must match a number in the tool results it cites.
"""

import re
from collections.abc import Iterator
from typing import Any

from hospitalops.graph.schemas import Claim, Report
from hospitalops.graph.state import Passage, ToolResult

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


def claims(report: Report) -> Iterator[tuple[str, Claim]]:
    for section in ("findings", "hypotheses", "policy_points", "recommendations"):
        for claim in getattr(report, section):
            yield section, claim


def check_report(report: Report, results: list[ToolResult], passages: list[Passage]) -> list[str]:
    """Problems in the draft, in plain words. An empty list means it passed."""
    outputs = {r.call_id: r.output for r in results if r.error is None}
    # A policy point may quote a number from its passage, such as a 20 minute standard.
    outputs |= {p.chunk_id: [n for n, _ in numbers_in(p.content)] for p in passages}
    data_ids = {r.call_id for r in results if r.error is None}
    known = set(outputs)
    problems = []
    if not report.findings and results:
        problems.append("The report has no findings.")
    for section, claim in claims(report):
        label = f"{section}: {claim.text[:60]!r}"
        if unknown := [e for e in claim.evidence if e not in known]:
            problems.append(f"{label} cites ids that do not exist: {', '.join(unknown)}")
        if section == "findings" and not any(e in data_ids for e in claim.evidence):
            problems.append(f"{label} cites no tool result")
        if section == "policy_points" and not claim.evidence:
            problems.append(f"{label} cites no policy passage")
        if section not in CHECKED_SECTIONS:
            continue
        cited = [v for e in claim.evidence if e in outputs for v in leaves(outputs[e])]
        for number, decimals in numbers_in(claim.text):
            if not matches(number, decimals, cited):
                problems.append(f"{label} has the number {number:g}, not found in its evidence")
    return problems
