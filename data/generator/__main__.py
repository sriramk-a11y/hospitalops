"""Write the dataset as CSV files plus a manifest of their SHA-256 hashes."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

from data.generator.simulate import COLUMNS, Tables, generate

DEFAULT_SEED = 42
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "generated"


def to_csv(tables: Tables, name: str) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS[name])
    writer.writerows(tables.rows[name])
    return buffer.getvalue().encode()


def hashes(tables: Tables) -> dict[str, str]:
    return {name: hashlib.sha256(to_csv(tables, name)).hexdigest() for name in COLUMNS}


def write(seed: int, out: Path) -> Tables:
    tables = generate(seed)
    out.mkdir(parents=True, exist_ok=True)
    for name in COLUMNS:
        (out / f"{name}.csv").write_bytes(to_csv(tables, name))
    manifest = {"seed": seed, "sha256": hashes(tables)}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return tables


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    tables = write(args.seed, args.out)
    for name in COLUMNS:
        print(f"{name:<14}{len(tables.rows[name]):>8} rows")


if __name__ == "__main__":
    main()
