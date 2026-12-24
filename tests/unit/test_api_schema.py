"""The web screen's types are generated from this file, so it must match the API."""

from pathlib import Path

from hospitalops.api.schema import schema


def test_the_saved_schema_is_up_to_date() -> None:
    saved = Path(__file__).parents[2] / "web" / "openapi.json"
    assert saved.read_text(encoding="utf-8") == schema(), "run `make types`"
