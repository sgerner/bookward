#!/usr/bin/env python3
"""Evaluate a short-library adjustment on readers active in both Amazon formats."""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
from importlib.metadata import version
from itertools import batched
import json
from pathlib import Path
import random
import sys
from tempfile import NamedTemporaryFile

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256
from afterword_engine.reader_model import MODEL_SHA256
from dual_format_data import BLOCK, PANELS, SINGLE_LIMITS, sample
from dual_format_decision import DRAWS, HISTORIES, STRESS_GROUPS, decision, require_validation, sample_failures
from dual_format_evaluation import ARMS, ENDPOINTS, METRICS, score_block, summarize
from evaluate_reader_ranking import AMAZON_DIGESTS
from evaluate_semantic_transfer import code_digest
from reader_model_data import PHASES, REVIEW_DIGESTS
from semantic_retrieval_vectors import BACKENDS, _key, embeddings, encoder

LOCAL = {"model": LocalHashingEmbedder.model, "dimensions": 768}


def inputs_version(backend, model):
    protocol = ROOT.parent / "docs" / "dual-format-study.md"
    return {
        "code": code_digest(), "protocol": sha256(protocol.read_bytes()).hexdigest(),
        "backend": backend, "embedding": model,
        "packages": {k: version(k) for k in ("numpy", "scipy", "scikit-learn")},
        "reviews": {**REVIEW_DIGESTS, **AMAZON_DIGESTS},
        "book_reference": REFERENCE_SHA256, "reader_model": MODEL_SHA256,
        "catalog": CATALOG_SHA256, "library": SUBJECTS_SHA256, "single_limits": SINGLE_LIMITS,
    }


def _subset(mapping, keys):
    return None if mapping is None else {k: mapping[k] for k in sorted(keys)}


def _task(block, catalog, backend, condition, reads, queries):
    history = {k for trial in block for _, k, _ in trial.history}
    targets = set(block[0].pool)
    return (
        block, _subset(catalog, targets | history), backend, condition,
        _subset(reads, history), _subset(queries, targets),
    )


def _resume(path, key, arms):
    with np.load(path, allow_pickle=False) as data:
        x = data["counts"]
        if (x.shape != (1 + len(arms), len(METRICS)) or x.dtype != np.float64
                or str(data["fingerprint"]) != key or str(data["digest"]) != sha256(x.tobytes()).hexdigest()):
            raise ValueError("Changed protocol, sample or damaged checkpoint")
    return x


def _save(path, key, x):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            np.savez(stream, counts=x, fingerprint=key, digest=sha256(x.tobytes()).hexdigest())
            stream.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _run(blocks, catalog, backend, condition, reads, queries, pool, workers, cache, fingerprint):
    arms = ARMS if condition == "both" else ENDPOINTS
    saved = {}
    pending = []
    for i, block in enumerate(blocks):
        path = cache / f"{condition}-{i:05d}.npz"
        key = _key(fingerprint, condition, i)
        if path.exists():
            saved[i] = _resume(path, key, arms)
        else:
            pending.append((i, path, key))
    print(condition, "groups", len(blocks), "pending", len(pending), flush=True)
    for group in batched(pending, 4 * workers):
        tasks = (_task(blocks[i], catalog, backend, condition, reads, queries) for i, _, _ in group)
        values = pool.map(score_block, tasks) if pool else map(score_block, tasks)
        for (i, path, key), x in zip(group, values, strict=True):
            _save(path, key, x)
            saved[i] = x
            if len(saved) % 25 == 0:
                print(condition, "complete", len(saved), "of", len(blocks), flush=True)
    return [saved[i] for i in range(len(blocks))]


def _evaluate(args, panels, catalog, cache, fingerprint, reads, queries):
    groups = {name: list(batched(panels[name], BLOCK)) for name in PANELS}
    sample_size = min(len(groups["both"]), STRESS_GROUPS[args.phase])
    stress = sorted(random.Random(373801).sample(range(len(groups["both"])), sample_size))
    groups["sparse"] = [groups["both"][i] for i in stress]
    results = {}
    with threadpool_limits(limits=1), (
        ProcessPoolExecutor(max_workers=args.workers) if args.workers > 1 else nullcontext(None)
    ) as pool:
        for name, batches in groups.items():
            values = _run(
                batches, catalog, args.backend, name, reads, queries,
                pool, args.workers, cache, fingerprint,
            )
            arms = ARMS if name == "both" else ENDPOINTS
            results[name] = summarize(values, arms, DRAWS)
            if name == "both":
                lengths = [len(b[0].history) for b in batches]
                slices = {"first": (2, 3), "later": (4, 5, 6)}
                slices.update({name: (int(name[-1]),) for name in HISTORIES})
                for label, sizes in slices.items():
                    part = [x for x, h in zip(values, lengths, strict=True) if h in sizes]
                    results[label] = summarize(part, arms, DRAWS) if part else {
                        "metrics": {}, "groups": 0, "readers": 0, "draws": DRAWS,
                    }
    return results


def study(args):
    if bool(args.validation) != (args.phase == "test"):
        raise ValueError("Supply a validation report only for test")
    local = args.backend == "local"
    factory = nullcontext((LOCAL, None)) if local else encoder(
        args.backend, args.bge_cache, args.ollama_port,
    )
    with factory as (model, encode):
        inputs = inputs_version(args.backend, model)
        if args.phase == "test":
            require_validation(json.loads(args.validation.read_text()), inputs)
        panels, catalog, counts, sample_hash = sample(args.amazon, args.phase)
        report = {
            "phase": args.phase, "inputs": inputs, "sampling": counts, "sample_digest": sample_hash,
            "panels": {},
        }
        if args.phase != "development" and sample_failures(counts, args.phase):
            report["decision"] = decision(report, inputs, args.phase)
            return report
        if any(not panel or len(panel) % BLOCK for panel in panels.values()):
            raise ValueError("Missing complete format panels")
        print("sample", {k: len(v) for k, v in panels.items()}, flush=True)
        fingerprint = _key(inputs, args.phase, sample_hash)
        work = args.cache / args.backend / args.phase
        work.mkdir(parents=True, exist_ok=True, mode=0o700)
        reads = queries = None
        if not local:
            reads, queries = embeddings(
                work / "vectors", inputs, sample_hash, panels["both"] + panels["single"], catalog, encode,
                include_seed_listings=False,
            )
    report["panels"] = _evaluate(args, panels, catalog, work, fingerprint, reads, queries)
    if inputs != inputs_version(args.backend, model):
        raise ValueError("Study version changed during the run")
    if args.phase != "development":
        report["decision"] = decision(report, inputs, args.phase)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--amazon", type=Path, required=True)
    parser.add_argument("--backend", choices=("local", *BACKENDS), required=True)
    parser.add_argument("--phase", choices=PHASES, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bge-cache", type=Path)
    parser.add_argument("--ollama-port", type=int, default=11434)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--validation", type=Path)
    args = parser.parse_args()
    if args.workers < 1 or args.output.exists():
        parser.error("Use a positive worker count and an unused report path")
    report = study(args)
    body = json.dumps(report, sort_keys=True, indent=2, allow_nan=False)
    with args.output.open("x") as f:
        f.write(body + "\n")
    if "decision" in report:
        print(json.dumps(report["decision"], sort_keys=True))
        if not report["decision"]["pass"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
