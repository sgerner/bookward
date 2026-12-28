#!/usr/bin/env python3
"""Offline, paired evaluation of mature-history recommendation adjustments."""
from __future__ import annotations

import argparse
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import json
import os
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256
from afterword_engine.reader_model import MODEL_SHA256
from afterword_engine.embeddings import LocalHashingEmbedder
from evaluate_catalog_confidence import _metrics, _trial_inputs
from evaluate_reader_ranking import AMAZON_DIGESTS, _vectors
from evaluate_semantic_transfer import _peer_metrics, options
from length_study_data import BLOCK as SHORT_BLOCK
from mature_challenger import ARMS, rank_arms, synopsis_index
from mature_decision import DRAWS, PANELS, decision, require_validation
from mature_reader_data import load
from reader_model_data import PHASES, REVIEW_DIGESTS, Trial
from semantic_retrieval_vectors import embeddings as semantic_embeddings
from semantic_embeddings import runtime as bge_runtime, verified_snapshot

BLOCKS = {"earlier": 10, "incomplete": 10, "books": SHORT_BLOCK,
          "books-blocked": SHORT_BLOCK, "kindle-blocked": SHORT_BLOCK}
METRICS = ("hits", "low", "new_author_hits", "filtered_high", "personal_high", "auc", "avoid_low_auc")
CONTROLS = ("v10", "perm", "choice", "sub")


def code_digest():
    """Bind the frozen protocol, evaluator, challenger and serving package."""
    protocol = ROOT.parent / "docs" / "mature-study.md"
    if not protocol.is_file():
        raise ValueError("Frozen docs/mature-study.md is required")
    paths = [protocol, *sorted((ROOT / "afterword_engine").rglob("*.py")),
             *sorted((ROOT / "scripts").glob("*.py"))]
    digest = sha256()
    for path in paths:
        digest.update(path.relative_to(ROOT.parent).as_posix().encode())
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def study_inputs(backend, model):
    return {"protocol_code": code_digest(), "backend": backend, "embedding": model,
            "packages": {k: version(k) for k in ("numpy", "scipy", "scikit-learn")},
            "book_reference": REFERENCE_SHA256, "reader_model": MODEL_SHA256,
            "catalog": CATALOG_SHA256, "library": SUBJECTS_SHA256,
            "reviews": {**REVIEW_DIGESTS, **AMAZON_DIGESTS}}


def _secure_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _cache_path(root, phase, fingerprint):
    _secure_dir(root)
    return root / f"{phase}-{fingerprint}.json"


def _serialize_panel(trials, catalog, counts):
    return {"counts": dict(counts), "catalog": catalog,
            "trials": [{"history": t.history, "target": t.target, "pool": t.pool} for t in trials]}


def _deserialize_panel(value):
    trials = [Trial([tuple(x) for x in t["history"]], [tuple(x) for x in t["target"]], t["pool"])
              for t in value["trials"]]
    return trials, value["catalog"], value["counts"]


def sample_panels(directory, phase, cache_root, sample_fingerprint):
    """Load a private, backend-independent trial cache for phase reuse."""
    cache = _cache_path(cache_root, phase, sample_fingerprint)
    if cache.exists():
        value = json.loads(cache.read_text())
        if value.get("fingerprint") != sample_fingerprint or value.get("phase") != phase:
            raise ValueError("Mature sample cache fingerprint mismatch")
        payload = {"phase": phase, "panels": value["panels"]}
        actual = sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()
        if actual != value.get("content_sha256"):
            raise ValueError("Mature sample cache content is damaged")
        return {name: _deserialize_panel(row) for name, row in value["panels"].items()}
    panels = load(directory, phase)
    content = {"phase": phase,
               "panels": {name: _serialize_panel(*panels[name]) for name in PANELS}}
    payload = {**content, "fingerprint": sample_fingerprint,
               "content_sha256": sha256(json.dumps(content, sort_keys=True, allow_nan=False).encode()).hexdigest()}
    temp = cache.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, sort_keys=True, allow_nan=False))
    os.chmod(temp, 0o600)
    temp.replace(cache)
    return panels


def _paired_summary(rows, blocks, metric, arm, control, *, seed):
    values, block_sums, block_counts = [], [], []
    base_values, arm_values = [], []
    offset = 0
    for size in blocks:
        chunk = rows[offset:offset + size]
        offset += size
        left = np.asarray([np.nan if r[arm][metric] is None else r[arm][metric] for r in chunk], dtype=float)
        right = np.asarray([np.nan if r[control][metric] is None else r[control][metric] for r in chunk], dtype=float)
        diffs = left - right
        valid = np.isfinite(diffs)
        finite = diffs[valid]
        values.extend(finite.tolist())
        block_sums.append(float(finite.sum()))
        block_counts.append(int(valid.sum()))
        base_values.extend(right[valid].tolist())
        arm_values.extend(left[valid].tolist())
    if offset != len(rows) or not any(block_counts):
        raise ValueError("Incomplete or empty paired metric")
    sums, counts = np.asarray(block_sums), np.asarray(block_counts)
    rng = np.random.default_rng(seed)
    sampled = rng.integers(len(sums), size=(DRAWS, len(sums)))
    numerator, denominator = sums[sampled].sum(axis=1), counts[sampled].sum(axis=1)
    valid_draws = denominator > 0
    boot = numerator[valid_draws] / denominator[valid_draws]
    return {"delta": float(np.mean(values)), "ci95": np.quantile(boot, (.025, .975)).tolist(),
            "draws": len(boot), "readers": len(values), "arm_mean": float(np.mean(arm_values)),
            "control_mean": float(np.mean(base_values))}


def summarize(rows, sizes):
    summary = {metric: {} for metric in METRICS}
    for mi, metric in enumerate(METRICS):
        for ci, control in enumerate(CONTROLS):
            summary[metric]["vs_" + control] = _paired_summary(
                rows, sizes, metric, "syn", control, seed=4619 + mi * 31 + ci,
            )
    return summary


def evaluate_panel(panel_name, trials, catalog, backend, cache, phase, bge_cache, port):
    # The panel format, not the observed count, defines its complete shared inventory.
    if not trials:
        raise ValueError("Empty mature reader panel")
    bs = BLOCKS[panel_name]
    nt = len(trials[0].target)
    if len(trials) % bs or len(trials[0].pool) != bs * nt:
        raise ValueError("Expected complete shared inventories")
    index = synopsis_index(catalog)
    local_embed = LocalHashingEmbedder()
    history_keys = {k for t in trials for _, k, _ in t.history}
    local_reads = _vectors(catalog, history_keys, query=False, model=local_embed)
    dense_reads = dense_queries = None
    if backend == "bge":
        from semantic_retrieval_vectors import encoder
        with encoder("bge", bge_cache, port) as (model, encode):
            version = {"backend": "bge", "embedding": model}
            dense_reads, dense_queries = semantic_embeddings(
                cache / phase / "bge" / panel_name, version, _sample_key(trials, catalog), trials,
                catalog, encode, include_seed_listings=False,
            )
    configuration = options("native")
    records = []
    for offset in range(0, len(trials), bs):
        block = trials[offset:offset + bs]
        pool = block[0].pool
        local_queries = _vectors(catalog, pool, query=True, model=local_embed)
        candidates_vectors = dense_queries if backend == "bge" else local_queries
        vectors = {i: candidates_vectors[k] for i, k in enumerate(pool, 1)}
        rows, pages = [], []
        for pos, trial in enumerate(block):
            history, candidates, labels, new = _trial_inputs(trial, catalog, "native", offset + pos)
            ranked = rank_arms(
                trial, history, candidates, index, offset + pos, configuration,
                local_reads, local_queries,
                dense_reads=dense_reads if backend == "bge" else None,
                dense_queries=dense_queries if backend == "bge" else None,
            )
            row, page = {}, {}
            for arm in ARMS:
                row[arm], page[arm] = _metrics(ranked[arm], vectors, labels, new)
            rows.append(row)
            pages.append(page)
        _peer_metrics(block, rows, pages, block_size=bs, targets=nt, arms=ARMS)
        records.extend(rows)
        if offset % 400 == 0:
            print(f"{phase} {len(records)} of {len(trials)}", flush=True)
    sizes = [bs] * (len(trials) // bs)
    return {"blocks": len(sizes), "readers": len(trials), "metrics": summarize(records, sizes)}


def _sample_key(trials, catalog):
    digest = sha256()
    for trial in trials:
        digest.update(repr((trial.history, trial.target, trial.pool)).encode())
    for key in sorted(catalog):
        digest.update(key.encode())
    return digest.hexdigest()


def study(args):
    # Fingerprint inputs before sample selection; a test cannot open without a
    # complete report from the exact same frozen validation run.
    model = {"kind": "local-hashing"}
    if args.backend == "bge":
        if args.bge_cache is None:
            raise ValueError("BGE requires an offline model cache")
        verified_snapshot(args.bge_cache)
        model = bge_runtime()
    inputs = study_inputs(args.backend, model)
    if args.phase == "test":
        if not args.validation:
            raise ValueError("A passing validation report is required")
        require_validation(json.loads(args.validation.read_text()), inputs)
    elif args.validation:
        raise ValueError("Validation report is accepted only for test")
    sample_fingerprint = sha256(json.dumps({"code": inputs["protocol_code"],
        "reviews": inputs["reviews"]}, sort_keys=True).encode()).hexdigest()
    panels = sample_panels(args.amazon, args.phase, args.sample_cache, sample_fingerprint)
    report = {"phase": args.phase, "inputs": inputs, "arms": list(ARMS), "populations": {}}
    for panel in PANELS:
        trials, catalog, counts = panels[panel]
        print(f"{panel} {args.phase} {args.backend}", flush=True)
        report["populations"][panel] = evaluate_panel(
            panel, trials, catalog, args.backend, args.cache, args.phase, args.bge_cache, args.ollama_port,
        )
        report["populations"][panel]["sampling"] = counts
        report["populations"][panel]["sample"] = _sample_key(trials, catalog)
    if study_inputs(args.backend, model) != inputs:
        raise ValueError("Study fingerprint changed during evaluation")
    report["decision"] = decision(report, inputs, args.phase)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--amazon", type=Path, required=True)
    parser.add_argument("--backend", choices=("local", "bge"), required=True)
    parser.add_argument("--phase", choices=PHASES, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--sample-cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bge-cache", type=Path)
    parser.add_argument("--ollama-port", type=int, default=11434)
    parser.add_argument("--validation", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file")
    with threadpool_limits(limits=1):
        report = study(args)
    with args.output.open("x") as out:
        json.dump(report, out, sort_keys=True, allow_nan=False, indent=2)
        out.write("\n")
    print(json.dumps(report["decision"], sort_keys=True))
    if args.phase != "development" and not report["decision"]["pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
