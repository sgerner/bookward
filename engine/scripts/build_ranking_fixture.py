"""Rebuild the public regression panel from the pinned Goodbooks v1.0 CSVs."""

import argparse
import gzip
import json
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate_reader_ranking import _mixed_pool, cases, goodbooks


def build(directory):
    histories, catalog = goodbooks(directory, "validation")
    # Disjoint hash-ordered slices, selected without inspecting star values.
    rng = random.Random(2612)
    records, keys = [], set()
    for offset, length in enumerate((5, 25, 100)):
        samples = list(cases(histories[offset::3], catalog, length, len(histories)))
        if len(samples) < 128:
            raise ValueError("Insufficient eligible readers")
        population = [k for _, target in samples for _, k, _ in target]
        for history, target in samples[:128]:
            pool = _mixed_pool(history, target, catalog, population, rng)
            keys.update(pool)
            keys.update(k for _, k, _ in history)
            records.append({"history": [[k, stars] for _, k, stars in history],
                            "pool": pool, "ratings": {k: stars for _, k, stars in target}})
    return {"catalog": {k: catalog[k] for k in keys}, "readers": records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    panel = build(args.directory)
    raw = json.dumps(panel, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    with args.output.open("xb") as stream:
        stream.write(gzip.compress(raw.encode(), mtime=0))
