#!/usr/bin/env python3
"""Measure experimental reading-experience cue coverage on public samples only.

Reads the four named Books/Kindle development and validation stage.py sample
files. No test phase, personal records, network, or serving changes are used.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE), str(ENGINE / "scripts")]

from afterword_engine.reading_experience import (
    _CONFLICTS, _PATTERNS, ExperienceProfile, extract_experience,
)
from reader_model_data import Trial

DATASETS = ("books", "kindle")
PHASES = ("development", "validation")


def _nonempty(value):
    return bool(value and value != "[]")


def _raw_description_cues(text):
    if not isinstance(text, str):
        return set()
    return {key for key, patterns in _PATTERNS.items() if any(pattern.search(text) for pattern in patterns)}


def measure(trials, catalog, *, enrich_history=False):
    """Aggregate candidate and history evidence; never return reader/item data."""
    counts = Counter()
    cue_counts = Counter()
    for trial in trials:
        rated, candidates = trial.rows(catalog)
        if enrich_history:
            rated = [{**row, "description": catalog[key].get("description", "")}
                     for row, (_, key, _) in zip(rated, trial.history, strict=True)]
        profile = ExperienceProfile.from_history(rated)
        support = Counter()
        signs = {}
        for _, entries in profile.observations:
            for cue, _, sign in entries:
                support[cue] += 1
                signs.setdefault(cue, set()).add(sign)
        counts["readers"] += 1
        counts["readers_with_history_cue"] += int(bool(profile.observations))
        counts["readers_with_repeated_cue"] += int(any(n >= 2 for n in support.values()))
        counts["readers_with_opposing_feedback"] += int(any(len(s) > 1 for s in signs.values()))
        counts["history_works"] += len(rated)
        counts["history_descriptions_present"] += sum(_nonempty(row.get("description")) for row in rated)
        counts["history_subjects_present"] += sum(_nonempty(row.get("catalog_subjects")) for row in rated)
        history_cues = [extract_experience(row) for row in rated]
        counts["history_works_with_cue"] += sum(bool(cues) for cues in history_cues)
        counts["history_subject_cue_works"] += sum("subject" in cues.values() for cues in history_cues)
        counts["history_description_cue_works"] += sum("description" in cues.values() for cues in history_cues)
        counts["history_observations_used"] += len(profile.observations)
        reader_changed = False
        for item in candidates:
            counts["candidates"] += 1
            counts["candidate_descriptions_present"] += int(_nonempty(item.get("description")))
            counts["candidate_subjects_present"] += int(_nonempty(item.get("genres")))
            cues = extract_experience(item)
            counts["candidate_works_with_cue"] += int(bool(cues))
            counts["candidate_subject_cue_works"] += int("subject" in cues.values())
            cue_counts.update(cues.keys())
            raw = _raw_description_cues(item.get("description"))
            description_cues = extract_experience({"description": item.get("description")})
            counts["candidate_raw_phrase_works"] += int(bool(raw))
            counts["candidate_description_cue_works"] += int(bool(description_cues))
            counts["candidate_raw_phrase_without_accepted_description_cue"] += int(bool(raw) and not description_cues)
            counts["candidate_raw_conflicting_family_works"] += int(any(len(raw & family) > 1 for family in _CONFLICTS))
            matched = set(cues) & support.keys()
            repeated = {key for key in matched if support[key] >= 2}
            counts["candidates_matching_history_cue"] += int(bool(matched))
            counts["candidates_matching_repeated_cue"] += int(bool(repeated))
            counts["candidates_matching_opposing_feedback"] += int(any(len(signs[key]) > 1 for key in repeated))
            adjustment = profile.adjustment(item)
            changed = adjustment.points != 0
            counts["candidates_nonzero"] += int(changed)
            counts["candidates_positive"] += int(adjustment.points > 0)
            counts["candidates_negative"] += int(adjustment.points < 0)
            counts["candidate_abstentions"] += int(not changed)
            reader_changed |= changed
        counts["readers_with_nonzero_candidate"] += int(reader_changed)
    return {"counts": dict(sorted(counts.items())), "candidate_cues": dict(sorted(cue_counts.items()))}


def load_public(samples_dir, dataset, phase):
    if dataset not in DATASETS or phase not in PHASES:
        raise ValueError("Only public development and validation samples are allowed")
    payload = json.loads((samples_dir / f"{dataset}_{phase}.json").read_text())
    return [Trial(**item) for item in payload["trials"]], payload["catalog"]


def report(samples_dir):
    results = {}
    for dataset in DATASETS:
        results[dataset] = {}
        for phase in PHASES:
            trials, catalog = load_public(samples_dir, dataset, phase)
            results[dataset][phase] = {
                "sample_sha256": hashlib.sha256((samples_dir / f"{dataset}_{phase}.json").read_bytes()).hexdigest(),
                "served": measure(trials, catalog),
                "diagnostic_history_descriptions": measure(trials, catalog, enrich_history=True),
            }
    return {"scope": "Public development and validation samples only; candidate pools, not live outcomes.",
            "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples_directory", type=Path, help="Directory with four public stage.py sample JSON files")
    args = parser.parse_args()
    try:
        result = report(args.samples_directory)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
