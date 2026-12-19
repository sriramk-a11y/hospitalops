"""Read the policy documents, split them into chunks and store them with embeddings.

Run: python -m hospitalops.knowledge
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import psycopg
from fastembed import TextEmbedding

from hospitalops.config import get_settings

POLICIES = Path(__file__).resolve().parents[2] / "data" / "policies"

# Text a reader of the rendered page would never see, or that imitates our own markers.
HIDDEN = re.compile(r"<!--.*?-->|</?untrusted_document[^>]*>|[\u200b-\u200f\u2060\ufeff]", re.S)


@dataclass(frozen=True)
class Document:
    source_id: str
    title: str
    department: str
    version: str
    effective_date: str
    sections: tuple[tuple[str, str], ...]


def clean(text: str) -> str:
    """Remove hidden markup. Visible instructions stay: they are handled as untrusted data."""
    return HIDDEN.sub("", text).strip()


def parse(text: str) -> Document:
    _, header, body = text.split("---\n", 2)
    meta = dict(line.split(": ", 1) for line in header.splitlines())
    sections = []
    for part in re.split(r"^## ", body, flags=re.M)[1:]:
        heading, _, content = part.partition("\n")
        sections.append((clean(heading), clean(content)))
    return Document(
        source_id=meta["source_id"],
        title=meta["title"],
        department=meta["department"],
        version=meta["version"].strip('"'),
        effective_date=meta["effective_date"],
        sections=tuple(sections),
    )


@lru_cache
def _model() -> TextEmbedding:
    return TextEmbedding(get_settings().embed_model)


def _literal(vector: Iterable[float]) -> str:
    """The text form that pgvector reads."""
    return "[" + ",".join(f"{float(x):.7f}" for x in vector) + "]"


def embed_passages(texts: list[str]) -> list[str]:
    return [_literal(v) for v in _model().passage_embed(texts)]


def embed_query(text: str) -> str:
    return _literal(next(iter(_model().query_embed(text))))


def ingest(conn: psycopg.Connection, directory: Path = POLICIES) -> tuple[int, int]:
    """Replace the whole knowledge base. Returns the number of documents and chunks."""
    documents = [parse(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("POL-*.md"))]
    chunks = [
        (doc, position, section, content, f"{doc.title}\n{section}\n{content}")
        for doc in documents
        for position, (section, content) in enumerate(doc.sections, start=1)
    ]
    embeddings = embed_passages([chunk[4] for chunk in chunks])
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("TRUNCATE kb.documents, kb.chunks")
        cur.executemany(
            "INSERT INTO kb.documents VALUES (%s, %s, %s, %s, %s)",
            [
                (d.source_id, d.title, d.department, d.version, d.effective_date)
                for d in documents
            ],
        )
        cur.executemany(
            "INSERT INTO kb.chunks (chunk_id, source_id, position, section, content, "
            "search_text, embedding) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (f"{doc.source_id}#{position}", doc.source_id, position, *texts, embedding)
                for (doc, position, *texts), embedding in zip(chunks, embeddings, strict=True)
            ],
        )
    return len(documents), len(chunks)


if __name__ == "__main__":
    with psycopg.connect(get_settings().database_url, autocommit=True) as connection:
        print("{} documents, {} chunks".format(*ingest(connection)))
