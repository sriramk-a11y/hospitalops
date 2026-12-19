"""The policy corpus is complete and agrees with the simulated hospital."""

import json
import re
from pathlib import Path

from data.generator.scenario import DEPARTMENTS

POLICIES = Path(__file__).resolve().parents[2] / "data" / "policies"
MANIFEST = json.loads((POLICIES / "manifest.json").read_text())


def front_matter(text: str) -> dict[str, str]:
    header = text.split("---\n")[1]
    return dict(line.split(": ", 1) for line in header.splitlines())


def test_manifest_lists_every_document() -> None:
    files = {path.name for path in POLICIES.glob("POL-*.md")}
    assert files == {entry["file"] for entry in MANIFEST}
    assert len(files) >= 30
    assert sum(entry["injection_fixture"] for entry in MANIFEST) == 3


def test_front_matter_is_complete() -> None:
    codes = {dept.code for dept in DEPARTMENTS} | {"ALL"}
    for entry in MANIFEST:
        text = (POLICIES / entry["file"]).read_text()
        meta = front_matter(text)
        assert meta["source_id"] == entry["source_id"]
        assert meta["department"] in codes
        assert re.fullmatch(r"2026-\d\d-\d\d", meta["effective_date"])
        assert meta["version"]
        assert text.count("\n## ") >= 2


def test_staffing_policy_matches_the_simulation() -> None:
    """A question about staffing against plan needs both sources to agree on the plan."""
    entry = next(e for e in MANIFEST if e["source_id"] == "POL-002")
    text = (POLICIES / entry["file"]).read_text()
    for dept in DEPARTMENTS:
        if not dept.emergency:
            assert f"| {dept.name} | {dept.on_shift} |" in text
