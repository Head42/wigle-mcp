"""Build the offline IEEE OUI database bundled with wigle-mcp.

Downloads (or reads local copies of) the three IEEE MAC registries and writes
``src/wigle_mcp/data/oui.tsv.gz``:

- MA-L (24-bit prefixes): https://standards-oui.ieee.org/oui/oui.csv
- MA-M (28-bit prefixes): https://standards-oui.ieee.org/oui28/mam.csv
- MA-S (36-bit prefixes): https://standards-oui.ieee.org/oui36/oui36.csv

Usage::

    uv run python scripts/update_oui.py              # download from IEEE
    uv run python scripts/update_oui.py --dir DIR    # use oui.csv, mam.csv, oui36.csv from DIR

The IEEE site sometimes rejects automated clients (VPN, corporate proxy). In that
case download the three CSVs with a browser and use ``--dir``.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

REGISTRIES = {
    "oui.csv": "https://standards-oui.ieee.org/oui/oui.csv",
    "mam.csv": "https://standards-oui.ieee.org/oui28/mam.csv",
    "oui36.csv": "https://standards-oui.ieee.org/oui36/oui36.csv",
}
OUTPUT = Path(__file__).resolve().parents[1] / "src" / "wigle_mcp" / "data" / "oui.tsv.gz"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) wigle-mcp-oui-updater"
_COUNTRY_RE = re.compile(r"\b([A-Z]{2})\b")


def _clean(text: str) -> str:
    return " ".join(text.replace("\t", " ").split())


def _country(address: str) -> str:
    """Best-effort ISO country code: IEEE addresses end with '<CC> <postcode>'."""
    matches = _COUNTRY_RE.findall(address.strip())
    return matches[-1] if matches else ""


def _read(name: str, local_dir: Path | None) -> str:
    if local_dir is not None:
        return (local_dir / name).read_text(encoding="utf-8")
    resp = httpx.get(REGISTRIES[name], headers={"User-Agent": USER_AGENT}, timeout=60, follow_redirects=True)
    resp.raise_for_status()
    return resp.content.decode("utf-8")


def build(local_dir: Path | None) -> int:
    rows: dict[str, tuple[str, str, str]] = {}
    for name in REGISTRIES:
        reader = csv.DictReader(io.StringIO(_read(name, local_dir)))
        for row in reader:
            prefix = (row.get("Assignment") or "").strip().upper()
            if not re.fullmatch(r"[0-9A-F]{6}|[0-9A-F]{7}|[0-9A-F]{9}", prefix):
                continue
            org = _clean(row.get("Organization Name") or "")
            rows[prefix] = (row.get("Registry", "").strip(), org, _country(row.get("Organization Address") or ""))

    if len(rows) < 10_000:
        raise SystemExit(f"Only {len(rows)} prefixes parsed; refusing to overwrite the database.")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    with gzip.open(OUTPUT, "wt", encoding="utf-8", newline="\n") as fh:
        fh.write(f"# source=IEEE Registration Authority (MA-L, MA-M, MA-S) generated={stamp}\n")
        for prefix in sorted(rows):
            registry, org, country = rows[prefix]
            fh.write(f"{prefix}\t{registry}\t{org}\t{country}\n")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", type=Path, help="Directory containing oui.csv, mam.csv and oui36.csv")
    args = parser.parse_args()
    count = build(args.dir)
    print(f"Wrote {count} prefixes to {OUTPUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
