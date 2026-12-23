"""Measure policy search on labelled questions. Run: python -m evals.retrieval

Recall@5 is the share of questions with at least one correct document in the top five
passages. The labels were written before the first measurement and not adjusted to it.
"""

import json
from pathlib import Path

from mcp_servers.knowledge import Search, search

QUESTIONS = Path(__file__).parent / "datasets" / "retrieval.jsonl"


def load_questions() -> list[tuple[str, set[str]]]:
    rows = [json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines()]
    return [(row["question"], set(row["source_ids"])) for row in rows]


def misses(mode: Search, k: int = 5) -> list[str]:
    return [
        question
        for question, gold in load_questions()
        if not gold & {passage.source_id for passage in search(question, k, mode=mode)}
    ]


def main() -> None:
    total = len(load_questions())
    for mode in Search:
        at_1, at_5 = misses(mode, 1), misses(mode, 5)
        print(
            f"{mode:<8} recall@1 {1 - len(at_1) / total:.2f}   recall@5 {1 - len(at_5) / total:.2f}"
        )
        for question in at_5:
            print(f"    missed: {question}")


if __name__ == "__main__":
    main()
