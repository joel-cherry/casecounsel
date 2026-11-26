"""Pick a corpus subset from the Hugging Face dataset and save it to data/raw/.

    python -m ingest.select_hf                        # defaults: 400 HC + 100 SC
    python -m ingest.select_hf --hc-limit 50 --sc-limit 10 --out /data/raw/small.parquet

Inside Docker:  docker compose exec api python -m ingest.select_hf

What it does (docs/ARCHITECTURE.md §5, decisions D-012/D-013/D-018):
- High Courts: reads a few random *row groups* of high_courts/test.parquet
  (each ~20k rows, ~35 MB download), keeps substantive judgments (length, year,
  real outcome, English), removes duplicate texts, then samples evenly across courts.
- Supreme Court: reads the English rows (cnr ends with _EN) of the chosen
  supreme_court files, runs the OCR cleanup to score quality, drops garbled or
  badly-bounded rows, and samples evenly across decades.
- Writes one Parquet file plus a .json file recording the settings and counts,
  so the selection can be reproduced exactly (fixed --seed).
"""

import argparse
import hashlib
import json
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from core.config import settings
from ingest.clean import normalise_whitespace
from ingest.sc_cleanup import parse_sc

KEEP_COLUMNS = [
    "cnr", "config", "full_text", "title", "judge", "decision_date", "disposal_nature_normalized",
    "case_type", "court_code", "year", "text_length",
]
DEFAULT_EXCLUDED_OUTCOMES = "withdrawn,transferred,closed,abated,settled"


def _fs():
    from huggingface_hub import HfFileSystem

    token = settings.hf_token.get_secret_value() if settings.hf_token else None
    return HfFileSystem(token=token)


def _open_parquet(fs, path: str) -> pq.ParquetFile:
    # 8 MB read blocks: big enough to be fast, small enough not to fetch whole files.
    return pq.ParquetFile(fs.open(path, "rb", block_size=8 * 1024 * 1024))


def _text_key(text: str) -> str:
    return hashlib.sha256(normalise_whitespace(text).lower().encode()).hexdigest()


def _mostly_english(text: str) -> bool:
    sample = text[:3000]
    ascii_letters = sum(c.isascii() and c.isalpha() for c in sample)
    letters = sum(c.isalpha() for c in sample)
    return letters > 0 and ascii_letters / letters > 0.95


def _round_robin(groups: dict[str, list], limit: int, rng: random.Random) -> list:
    """Take one item from each group in turn until `limit` items are picked."""
    for items in groups.values():
        rng.shuffle(items)
    keys = sorted(groups)
    picked: list = []
    while len(picked) < limit and any(groups[k] for k in keys):
        for k in keys:
            if groups[k] and len(picked) < limit:
                picked.append(groups[k].pop())
    return picked


# ------------------------------------------------------------------ High Courts


def select_high_courts(args, fs, rng: random.Random, seen: set[str]) -> tuple[pd.DataFrame, dict]:
    path = f"datasets/{settings.hf_dataset}/high_courts/test.parquet"
    pf = _open_parquet(fs, path)
    n_groups = pf.metadata.num_row_groups
    chosen = sorted(rng.sample(range(n_groups), min(args.hc_row_groups, n_groups)))
    excluded = {o.strip() for o in args.exclude_outcomes.split(",") if o.strip()}
    year_from, year_to = (int(y) for y in args.hc_years.split("-"))

    stats = defaultdict(int)
    by_court: dict[str, list[dict]] = defaultdict(list)
    for k, group in enumerate(chosen, start=1):
        t0 = time.time()
        df = pf.read_row_group(group).to_pandas()
        stats["rows_read"] += len(df)
        df = df[
            df.text_length.between(args.min_chars, args.max_chars)
            & df.year.between(year_from, year_to)
            & ~df.disposal_nature_normalized.isin(excluded)
            & (df.disposal_nature_normalized.fillna("") != "")
        ]
        kept = 0
        for row in df.to_dict("records"):
            if not _mostly_english(row["full_text"]):
                stats["non_english"] += 1
                continue
            key = _text_key(row["full_text"])
            if key in seen:
                stats["duplicates"] += 1
                continue
            seen.add(key)
            row["config"] = "high_courts"
            by_court[row["cnr"][:4]].append(row)
            kept += 1
        stats["candidates"] += kept
        print(f"  HC row group {group} ({k}/{len(chosen)}): {kept} candidates  [{time.time() - t0:.0f}s]")

    picked = _round_robin(by_court, args.hc_limit, rng)
    stats["courts_available"] = len(by_court)
    stats["row_groups"] = chosen
    return pd.DataFrame(picked), dict(stats)


# ------------------------------------------------------------------ Supreme Court


def select_supreme_court(args, fs, rng: random.Random, seen: set[str]) -> tuple[pd.DataFrame, dict]:
    stats = defaultdict(int)
    by_decade: dict[str, list[dict]] = defaultdict(list)
    for split in [s.strip() for s in args.sc_files.split(",") if s.strip()]:
        pf = _open_parquet(fs, f"datasets/{settings.hf_dataset}/supreme_court/{split}.parquet")
        for group in range(pf.metadata.num_row_groups):
            df = pf.read_row_group(group).to_pandas()
            stats["rows_read"] += len(df)
            df = df[df.cnr.str.endswith("_EN") & df.text_length.between(args.sc_min_chars, args.max_chars)]
            for row in df.to_dict("records"):
                stats["english_rows"] += 1
                parsed = parse_sc(row["full_text"], row["cnr"])
                if parsed.boundary_uncertain:
                    stats["boundary_uncertain"] += 1
                    continue
                if not parsed.judgment_found:  # can't separate the reporter's headnote from the court's words
                    stats["no_judgment_start"] += 1
                    continue
                if parsed.quality < settings.sc_min_quality:
                    stats["low_quality"] += 1
                    continue
                key = _text_key(row["full_text"])
                if key in seen:
                    stats["duplicates"] += 1
                    continue
                seen.add(key)
                row["config"] = "supreme_court"
                by_decade[f"{int(row['year']) // 10 * 10}s"].append(row)
                stats["candidates"] += 1
        print(f"  SC {split}: {stats['candidates']} candidates so far")

    picked = _round_robin(by_decade, args.sc_limit, rng)
    stats["decades_available"] = sorted(by_decade)
    return pd.DataFrame(picked), dict(stats)


# ------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m ingest.select_hf", description=__doc__.splitlines()[0])
    p.add_argument("--hc-limit", type=int, default=400)
    p.add_argument("--hc-row-groups", type=int, default=8, help="random row groups of high_courts/test.parquet to scan")
    p.add_argument("--hc-years", default="2015-2026")
    p.add_argument("--sc-limit", type=int, default=100)
    p.add_argument("--sc-files", default="test,validation", help="supreme_court splits to scan (train is 450 MB)")
    p.add_argument("--min-chars", type=int, default=10_000, help="High Court minimum length")
    p.add_argument("--sc-min-chars", type=int, default=6_000, help="Supreme Court minimum length")
    p.add_argument("--max-chars", type=int, default=200_000)
    p.add_argument("--exclude-outcomes", default=DEFAULT_EXCLUDED_OUTCOMES)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", type=Path, default=Path("/data/raw/hf_subset.parquet"))
    args = p.parse_args(argv)

    rng = random.Random(args.seed)
    fs = _fs()
    seen: set[str] = set()
    started = time.time()

    frames, report = [], {"settings": {k: str(v) for k, v in vars(args).items()}}
    if args.hc_limit > 0:
        print(f"High Courts: scanning {args.hc_row_groups} row groups...")
        hc, report["high_courts"] = select_high_courts(args, fs, rng, seen)
        frames.append(hc)
        print(f"  -> picked {len(hc)} from {report['high_courts']['courts_available']} courts")
    if args.sc_limit > 0:
        print(f"Supreme Court: scanning {args.sc_files}...")
        sc, report["supreme_court"] = select_supreme_court(args, fs, rng, seen)
        frames.append(sc)
        print(f"  -> picked {len(sc)} across {report['supreme_court']['decades_available']}")

    out = pd.concat(frames, ignore_index=True)
    out = out[[c for c in KEEP_COLUMNS if c in out.columns]]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(args.out, index=False)

    report["picked"] = {
        "total": len(out),
        "by_config": out.config.value_counts().to_dict(),
        "by_court_prefix": out[out.config == "high_courts"].cnr.str[:4].value_counts().to_dict(),
        "seconds": round(time.time() - started),
    }
    report_path = args.out.with_suffix(".selection.json")
    report_path.write_text(json.dumps(report, indent=2, default=str))
    print(f"\nWrote {len(out)} judgments to {args.out}\nSelection report: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
