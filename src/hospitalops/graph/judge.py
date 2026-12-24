"""The Verifier's second stage: which claims the judge reads, and what its verdicts mean.

The judge answers the one question code cannot: does the cited evidence support the words?
Its verdicts can send a draft back or warn the reviewer. They never approve anything.
"""

from hospitalops.graph.checks import claims
from hospitalops.graph.schemas import Claim, JudgeReport, Report, Support, Verdict
from hospitalops.graph.state import Problem, ProblemKind

# Recommendations are proposals, so there is no fact in them to support.
JUDGED_SECTIONS = ("findings", "hypotheses", "policy_points")
SEVERITY = {Support.SUPPORTED: 0, Support.PARTLY: 1, Support.UNSUPPORTED: 2}
KINDS = {
    Support.PARTLY: (ProblemKind.PARTLY, "is only partly supported"),
    Support.UNSUPPORTED: (ProblemKind.UNSUPPORTED, "is not supported by its evidence"),
}


def claims_to_judge(report: Report) -> dict[str, Claim]:
    """Each claim under the id the judge uses for it, such as findings-1.

    The summary is judged against everything the rest of the report cites.
    """
    evidence = list(dict.fromkeys(e for _, _, claim in claims(report) for e in claim.evidence))
    judged = {"summary": Claim(text=report.summary, evidence=evidence)}
    for section, index, claim in claims(report):
        if section in JUDGED_SECTIONS:
            judged[f"{section}-{index + 1}"] = claim
    return judged


def judge_problems(report: Report, answer: JudgeReport) -> list[Problem]:
    """The verdicts as problems. A claim without a verdict is a problem too, not a pass."""
    worst: dict[str, Verdict] = {}
    for verdict in answer.verdicts:
        seen = worst.get(verdict.claim)
        if seen is None or SEVERITY[verdict.support] > SEVERITY[seen.support]:
            worst[verdict.claim] = verdict
    problems = []
    for name in claims_to_judge(report):
        section, _, number = name.partition("-")
        index = int(number) - 1 if number else 0
        found = worst.get(name)
        if found is None:
            kind, text = ProblemKind.NOT_JUDGED, "was not judged"
        elif found.support is Support.SUPPORTED:
            continue
        else:
            kind, text = KINDS[found.support]
            text += f": {found.reason[:200]}"
        problems.append(Problem(kind=kind, text=text, section=section, index=index))
    return problems
