"""Compare the working tree's local Discover ranking with a trusted Git revision."""

import argparse
from hashlib import sha256
import gzip
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "benchmarks/ranking/goodbooks.json.gz"
DIGEST = "5c9a1e11286efc386ba07a2127478f7e42df3d701a2015fdd135ca3172a5be5f"
LENGTHS = (5, 25, 100)
METRICS = ("hits", "low", "new_author_hits", "judged", "auc", "avoid_low_auc")


def panel():
    raw = gzip.decompress(FIXTURE.read_bytes())
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError("Unexpected Goodbooks panel. Check the fixture and benchmark version.")
    return json.loads(raw)


def score(engine, references, count, rotate):
    # Start each arm in a fresh interpreter. Resolve the selected engine
    # before any helper can import the installed editable package.
    sys.path.insert(0, str(engine))
    import afterword_engine
    if Path(afterword_engine.__file__).resolve().parent != engine / "afterword_engine":
        raise RuntimeError("Wrong engine checkout")
    from afterword_engine.ranking import LOCAL_CONFIDENCE_MIN_RATINGS, rank_candidates_with_profile, short_local_history_limit
    from evaluate_reader_model import (
        _check_rows, _measures, _vectors, book_row_author_identity_keys_readonly,
        diversify_discovery_slate, load_book_reference, load_open_catalog, load_reader_model,
        prepare_read_profile,
    )
    from afterword_engine.embeddings import LocalHashingEmbedder
    from reader_model_data import Trial

    data = panel()
    catalog = data["catalog"]
    ref = model = topics = None
    if references:
        ref, model, topics = load_book_reference(), load_reader_model(), load_open_catalog()
        if ref is None or model is None or getattr(topics, "library", None) is None:
            raise ValueError("Expected all four reference files")
    embed = LocalHashingEmbedder()
    records = []
    for length in LENGTHS:
        group = [r for r in data["readers"] if len(r["history"]) == length][:count]
        reads = _vectors(catalog, [k for r in group for k, _ in r["history"]], query=False, model=embed)
        queries = _vectors(catalog, [k for r in group for k in r["pool"]], query=True, model=embed)
        for r in group:
            trial = Trial([(None, k, v) for k, v in r["history"]], [], r["pool"])
            history, pool = trial.rows(catalog)
            _check_rows(history, pool)
            if rotate:
                stars = [h["rating"] for h in history]
                for h, value in zip(history, stars[1:] + stars[:1], strict=True):
                    h["rating"] = value
            known = set().union(*(book_row_author_identity_keys_readonly(h) for h in history))
            new = {c["id"] for c in pool if not book_row_author_identity_keys_readonly(c) & known}
            profile = prepare_read_profile(history, [reads[k] for k, _ in r["history"]],
                                           exact_words=True, semantic_interests=False)
            vectors = np.stack([queries[k] for k in trial.pool])
            ranked = rank_candidates_with_profile(
                profile, pool, vectors, publication_era=False, book_reference=ref, reader_model=model,
                open_catalog=topics, reader_interests=True, calibrated_topics=True,
                min_personal_ratings=LOCAL_CONFIDENCE_MIN_RATINGS,
                short_local_history_through=short_local_history_limit(
                    local=True, book_reference=ref, reader_model=model, open_catalog=topics),
            )
            ordered = sorted(ranked, key=lambda row: (-row["score"], row["id"]))
            slate, _ = diversify_discovery_slate(ordered, dict(enumerate(vectors, 1)))
            labels = {i: r["ratings"][k] for i, k in enumerate(trial.pool, 1) if k in r["ratings"]}
            values = _measures(slate, ranked, labels, new, set())
            records.append([values[m] for m in METRICS])
    return records


# Five outcomes in each of two real configurations. Neither rotated ratings
# nor subgroup tables are additional opportunities to fail a PR.
QUALITY = ("hits", "low", "new_author_hits", "auc", "avoid_low_auc")
ALPHA = .05


def adjusted_regression_p(losses):
    """One-sided paired randomization test, positive differences mean harm."""
    losses = losses[losses != 0]
    observed = losses.sum()
    if observed <= 0:
        return 1.0
    rng = np.random.default_rng(2612)
    extreme = 0
    draws = 19_999
    for start in range(0, draws, 512):
        flips = rng.integers(0, 2, (min(512, draws - start), len(losses)), dtype=np.int8)
        simulated = ((2 * flips - 1) * losses).sum(axis=1)
        extreme += int(np.count_nonzero(simulated >= observed - 1e-12))
    # Include the observed assignment. Bonferroni works across correlated outcomes.
    return min(1.0, (extreme + 1) * (2 * len(QUALITY)) / (draws + 1))


def paired(base, head, *, test_quality=False):
    if len(base) != len(head):
        raise ValueError("Different panel sizes")
    result = {}
    for i, name in enumerate(METRICS):
        pairs = [(a[i], b[i]) for a, b in zip(base, head, strict=True)]
        if any((a is None) != (b is None) for a, b in pairs):
            raise ValueError("Changed metric support")
        valid = [(a, b) for a, b in pairs if a is not None]
        if not valid:
            result[name] = {"n": 0}
            continue
        values = np.asarray(valid, dtype=float)
        if not np.isfinite(values).all():
            raise ValueError("Nonfinite measurement")
        diffs = values[:, 1] - values[:, 0]
        boot = np.random.default_rng(2612).choice(diffs, (2000, len(diffs))).mean(axis=1)
        result[name] = {"n": len(valid), "base": float(values[:, 0].mean()),
                        "head": float(values[:, 1].mean()), "delta": float(diffs.mean()),
                        "ci95": np.quantile(boot, [.025, .975]).tolist()}
        if test_quality and name in QUALITY:
            result[name]["adjusted_p"] = adjusted_regression_p(diffs if name == "low" else -diffs)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main", help="Trusted local Git revision")
    parser.add_argument("--quick", action="store_true", help="Only four readers per group for smoke testing")
    parser.add_argument("--no-reference", action="store_true", help="Disable community references in both arms")
    parser.add_argument("--rotate", action="store_true", help="Rotate historical stars within each reader in both arms")
    parser.add_argument("--markdown", action="store_true", help="Print a PR-ready table instead of JSON")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    count = 4 if args.quick else 128
    if args.worker:
        print(json.dumps(score(args.worker, not args.no_reference, count, args.rotate), allow_nan=False))
        return

    def git(*cmd):
        return subprocess.check_output(["git", *cmd], cwd=ROOT)

    def run(engine):
        return json.loads(subprocess.check_output(
            [sys.executable, __file__, *sys.argv[1:], "--worker", str(engine)],
            env=dict(os.environ, PYTHONHASHSEED="0", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1"),
        ))

    base = git("rev-parse", "--verify", "--end-of-options", args.base + "^{commit}").decode().strip()
    with tempfile.TemporaryDirectory() as tmp:
        archive = git("archive", base, "engine/afterword_engine")
        with tarfile.open(fileobj=io.BytesIO(archive)) as files:
            files.extractall(tmp, filter="data")
        before = run(Path(tmp).resolve() / "engine")
    after = run(ROOT / "engine")
    if len(before) != len(after) or len(after) != count * len(LENGTHS):
        raise ValueError("Incomplete benchmark")
    testing = not (args.quick or args.rotate)
    groups = {"all": paired(before, after, test_quality=testing)}
    failures = []
    if testing:
        failures = [k for k in QUALITY if groups["all"][k]["adjusted_p"] <= ALPHA]
    for i, length in enumerate(LENGTHS):
        group = slice(i * count, (i + 1) * count)
        groups[str(length)] = paired(before[group], after[group])
    report = {
        "base": base, "head": git("rev-parse", "HEAD").decode().strip(),
        "dirty": bool(git("status", "--porcelain")), "fixture_sha256": DIGEST,
        "references": not args.no_reference, "quick": args.quick, "groups": groups,
        "rotate": args.rotate, "regressions": failures if testing else None,
    }
    if args.markdown:
        print(f"Base `{base}` → head `{report['head']}` (dirty={report['dirty']})")
        if testing:
            print("\nSignificant regressions: " + (", ".join(failures) or "none detected"))
        print(f"\nPanel `{DIGEST}`, quick={args.quick}, references={not args.no_reference}, rotate={args.rotate}")
        print("\n| History | Metric | Readers | Base | Head | Change | Paired 95% interval |")
        print("|---|---|---:|---:|---:|---:|---:|")
        for group, metrics in groups.items():
            for name, m in metrics.items():
                if m["n"]:
                    lo, hi = m["ci95"]
                    print(f"| {group} | {name} | {m['n']} | {m['base']:.5f} | {m['head']:.5f} "
                          f"| {m['delta']:+.5f} | [{lo:+.5f}, {hi:+.5f}] |")
                else:
                    print(f"| {group} | {name} | 0 | — | — | — | — |")
    else:
        print(json.dumps(report, indent=2, allow_nan=False))
    if failures:
        for key in failures:
            metric = groups["all"][key]
            print(f"Ranking regression: {key} {metric['delta']:+.5f}, "
                  f"adjusted p={metric['adjusted_p']:.5f}", file=sys.stderr)
        raise SystemExit(3)


if __name__ == "__main__":
    main()
