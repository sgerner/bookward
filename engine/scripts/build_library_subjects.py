#!/usr/bin/env python3
"""Build a deterministic topic index from Seattle Public Library metadata.

The output has hashed lookup keys and topic codes, plus strengths of repeated
topic associations. Neither checkout counts nor monthly repetition are used.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import tempfile
import zipfile

import numpy as np

from afterword_engine.identity import book_identity
from afterword_engine.lexical import title_terms
from afterword_engine.open_catalog import catalog_key, topic_key

SOURCE_SHA256 = "8ca3036ed886660b01e6b3c93bf376c2131e2c385d29347ea73199749195872e"
MIN_TOPIC_WORKS = 20
MAX_TOPICS_PER_WORK = 6
MATERIAL_TYPES = frozenset({"BOOK", "EBOOK", "AUDIOBOOK"})
_READER_SUFFIX = re.compile(
    r"\s+(?:\((?:un)?abridged\)|\[(?:electronic resource|sound recording)\])\.?$",
    re.IGNORECASE,
)
_CREATOR_YEAR_SUFFIX = re.compile(
    r",?\s+(?:[bcd]\.?\s*)?(?:1[0-9]{3}|20[0-2]\d)(?:-\d*)?\.?$",
    re.IGNORECASE,
)
_BLOCKED_TOPIC_PARTS = (
    "bestseller", "best seller", "electronic books", "electronic audio",
    "electronic resource", "audiobook", "nyt", "new york times", "opf",
    "amazon", "ebook", "large print", "large type", "overdrive",
)
_GENERIC_TOPICS = frozenset({
    "fiction", "general", "juvenile", "adult fiction", "literature",
    "miscellanea", "miscellaneous", "picture books", "spoken word", "spanish",
    "russian", "french", "american fiction", "translations into english",
    "english fiction", "english", "textbooks", "magazines", "foreign language study",
})


def identify_work(title: str | None, creator: str | None, material_type: str | None) -> str | None:
    """Apply the conservative title/creator handling used by the SPL prototype."""
    title = str(title or "")
    creator = str(creator or "")
    material = str(material_type or "").strip().upper()
    if material not in MATERIAL_TYPES or not title or not creator or len(title) > 512 or len(creator) > 200:
        return None
    if material == "BOOK":
        title = title.partition(" / ")[0].strip()
        creator = _CREATOR_YEAR_SUFFIX.sub("", creator).strip().rstrip(".,")
        parts = creator.split(", ")
        if len(parts) != 2:
            return None
        creator = f"{parts[1]} {parts[0]}"
    elif "," in creator:
        return None
    title = _READER_SUFFIX.sub("", title).strip()
    identity = book_identity(title, creator)
    canonical_title, _, canonical_creator = identity.partition("\x1f")
    if len(canonical_title) < 2 or len(canonical_creator) < 3:
        return None
    if canonical_creator in {"anonymous", "various", "unknown", "various authors", "unknown author", "multiple authors"}:
        return None
    return identity


def normalize_subject(value: str) -> str:
    """Normalize one subject while excluding generic formats and noise."""
    value = str(value or "")
    topic = topic_key(value)
    if (
        not topic
        or len(topic) > 72
        or any(part in topic for part in _BLOCKED_TOPIC_PARTS)
        or topic in _GENERIC_TOPICS
    ):
        return ""
    if topic.endswith(" juvenile fiction"):
        topic = topic[:-17]
    return topic


def normalize_subjects(value: str | None) -> tuple[str, ...]:
    """Keep the first 20 source labels, deduplicated in source order."""
    return tuple(
        dict.fromkeys(
            topic
            for raw in str(value or "").split(", ")[:20]
            if (topic := normalize_subject(raw))
        )
    )


def eligible_checkout_row(row: dict[str, str]) -> bool:
    """Use monthly checkout metadata from April 2005 through December 2019."""
    if str(row.get("materialtype") or "").strip().upper() not in MATERIAL_TYPES:
        return False
    try:
        year = int(row.get("checkoutyear") or "")
        month = int(row.get("checkoutmonth") or "")
    except ValueError:
        return False
    return 2005 <= year < 2020 and 1 <= month <= 12 and (year > 2005 or month >= 4)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _work_topic_scores(observations: list[tuple[str, ...]]) -> list[str]:
    features: defaultdict[str, float] = defaultdict(float)
    for subjects in sorted(observations):
        for index, subject in enumerate(subjects):
            features[subject] += 1 / (1 + index) ** 0.6
    return sorted(features, key=lambda subject: (-features[subject], subject))


def _topic_associations(works) -> dict[str, np.ndarray]:
    """Select recurring author and title-word associations across distinct works."""
    counts: Counter[str] = Counter()
    together: defaultdict[str, Counter[int]] = defaultdict(Counter)
    topics: Counter[int] = Counter()
    total = 0
    for identity, labels in works:
        title, _, author = identity.partition("\x1f")
        # Keep names and words in disjoint namespaces. A single surname
        # provides too little evidence to identify the author.
        sources = [f"word:{word}" for word in title_terms(title)]
        if len(author) >= 6 and " " in author:
            sources.append(f"author:{author}")
        counts.update(sources)
        for source in sources:
            together[source].update(labels)
        topics.update(labels)
        total += 1

    selected = {}
    for source, count in counts.items():
        author = source.startswith("author:")
        if count < (3 if author else 6):
            continue
        pairs = []
        for code, support in together[source].items():
            if support < (3 if author else 5):
                continue
            # Require both high support for this source and a large lift
            # above the marginal topic frequency. Shrink rare coincidences.
            fraction = (support - 0.75) / (count + 2)
            lift = fraction / (topics[code] / total + 0.003)
            if fraction < (0.18 if author else 0.075) or lift <= (2.5 if author else 3.5):
                continue
            strength = math.sqrt(fraction * math.log(lift))
            if round(strength, 4) >= (0.70 if author else 0.75):
                pairs.append((strength, code))
        if pairs:
            key = catalog_key(source)
            if key in selected:
                raise ValueError("Subject association key collision")
            selected[key] = sorted(pairs, key=lambda pair: (-pair[0], pair[1]))[:4]
    keys = np.asarray(sorted(selected), dtype="<u8")
    codes = np.zeros((4, len(keys)), dtype="<u2")
    strengths = np.zeros_like(codes)
    for column, key in enumerate(keys):
        for row, (strength, code) in enumerate(selected[int(key)]):
            codes[row, column] = code
            strengths[row, column] = round(10_000 * min(1, round(strength, 4)))
    return {"cue_keys": keys, "cue_labels": codes, "cue_weights": strengths}


def _write_deterministic_npz(path: Path, **arrays: np.ndarray) -> None:
    """Write fixed-order .npy members with stable ZIP metadata and compression."""
    created = False
    try:
        with path.open("xb") as target:
            created = True
            with zipfile.ZipFile(
                target, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
            ) as archive:
                for name, values in arrays.items():
                    member = zipfile.ZipInfo(f"{name}.npy", date_time=(1980, 1, 1, 0, 0, 0))
                    member.compress_type = zipfile.ZIP_DEFLATED
                    member.create_system = 3
                    member.external_attr = 0o600 << 16
                    with archive.open(member, mode="w") as stream:
                        np.lib.format.write_array(stream, values, allow_pickle=False)
    except Exception:
        if created:
            path.unlink(missing_ok=True)
        raise


def build_library_subjects(
    source_path: Path,
    output_path: Path,
    *,
    expected_source_sha256: str = SOURCE_SHA256,
) -> dict[str, int | str]:
    """Build the fixed top-six subject index, refusing a changed source or overwrite."""
    source_path = Path(source_path)
    output_path = Path(output_path)
    if output_path.exists():
        raise FileExistsError(output_path)
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    source_digest = sha256_file(source_path)
    if source_digest.casefold() != expected_source_sha256.casefold():
        raise ValueError("SPL checkout source checksum mismatch")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    source_rows = 0
    unique_work_subjects = 0
    unique_work_subject_pairs = 0
    topic_counts: Counter[str] = Counter()
    with tempfile.TemporaryDirectory(prefix="library-subjects-", dir=output_path.parent) as temp_dir:
        database_path = Path(temp_dir) / "subjects.sqlite3"
        with sqlite3.connect(database_path) as database:
            database.execute("PRAGMA journal_mode=OFF")
            database.execute("PRAGMA synchronous=OFF")
            database.execute("PRAGMA temp_store=FILE")
            database.execute("PRAGMA cache_size=-32768")
            database.execute(
                "CREATE TABLE observations (identity TEXT NOT NULL, subjects TEXT NOT NULL, "
                "PRIMARY KEY(identity, subjects)) WITHOUT ROWID"
            )
            pending: list[tuple[str, str]] = []
            with source_path.open("r", newline="", encoding="utf-8-sig") as source:
                rows = csv.DictReader(source)
                required = {"materialtype", "checkoutyear", "checkoutmonth", "title", "creator", "subjects"}
                if rows.fieldnames is None or not required.issubset(rows.fieldnames):
                    raise ValueError("SPL CSV is missing required metadata columns")
                for row in rows:
                    if not eligible_checkout_row(row):
                        continue
                    identity = identify_work(row.get("title"), row.get("creator"), row.get("materialtype"))
                    subjects = normalize_subjects(row.get("subjects"))
                    if identity is None or not subjects:
                        continue
                    source_rows += 1
                    pending.append((identity, json.dumps(subjects, ensure_ascii=False, separators=(",", ":"))))
                    if len(pending) >= 4096:
                        database.executemany("INSERT OR IGNORE INTO observations VALUES (?, ?)", pending)
                        database.commit()
                        pending.clear()
            if pending:
                database.executemany("INSERT OR IGNORE INTO observations VALUES (?, ?)", pending)
                database.commit()
            unique_work_subject_pairs = int(
                database.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
            )

            database.execute(
                "CREATE TABLE work_scores (identity TEXT PRIMARY KEY, subjects TEXT NOT NULL) WITHOUT ROWID"
            )
            cursor = database.execute("SELECT identity, subjects FROM observations ORDER BY identity, subjects")
            current_identity: str | None = None
            observations: list[tuple[str, ...]] = []

            def flush_work(identity: str, work_subjects: list[tuple[str, ...]]) -> None:
                nonlocal unique_work_subjects
                ranked = _work_topic_scores(work_subjects)
                unique_work_subjects += 1
                topic_counts.update(ranked)
                database.execute(
                    "INSERT INTO work_scores VALUES (?, ?)",
                    (identity, json.dumps(ranked, ensure_ascii=False, separators=(",", ":"))),
                )

            for identity, encoded_subjects in cursor:
                subjects = tuple(json.loads(encoded_subjects))
                if current_identity is not None and identity != current_identity:
                    flush_work(current_identity, observations)
                    observations.clear()
                current_identity = identity
                observations.append(subjects)
            if current_identity is not None:
                flush_work(current_identity, observations)
            database.commit()

            vocabulary = sorted(topic for topic, count in topic_counts.items() if count >= MIN_TOPIC_WORKS)
            if len(vocabulary) > np.iinfo(np.uint16).max:
                raise ValueError("SPL subject vocabulary does not fit 1-based uint16 labels")
            topic_hashes = [catalog_key(topic) for topic in vocabulary]
            if len(set(topic_hashes)) != len(topic_hashes):
                raise ValueError("SPL subject hash collision")
            topic_codes = {topic: index + 1 for index, topic in enumerate(vocabulary)}

            database.execute(
                "CREATE TABLE packed (key BLOB PRIMARY KEY, identity TEXT UNIQUE NOT NULL, "
                "labels TEXT NOT NULL) WITHOUT ROWID"
            )
            for identity, encoded_topics in database.execute(
                "SELECT identity, subjects FROM work_scores ORDER BY identity"
            ):
                codes = [topic_codes[topic] for topic in json.loads(encoded_topics) if topic in topic_codes][
                    :MAX_TOPICS_PER_WORK
                ]
                if not codes:
                    continue
                key = catalog_key(identity)
                key_bytes = key.to_bytes(8, "big", signed=False)
                try:
                    database.execute(
                        "INSERT INTO packed VALUES (?, ?, ?)",
                        (key_bytes, identity, json.dumps(codes, separators=(",", ":"))),
                    )
                except sqlite3.IntegrityError as error:
                    raise ValueError("SPL canonical work key collision") from error
            database.commit()
            work_count = int(database.execute("SELECT COUNT(*) FROM packed").fetchone()[0])
            keys = np.empty(work_count, dtype="<u8")
            labels = np.zeros((MAX_TOPICS_PER_WORK, work_count), dtype="<u2")
            for index, (key_bytes, encoded_codes) in enumerate(
                database.execute("SELECT key, labels FROM packed ORDER BY key")
            ):
                keys[index] = int.from_bytes(key_bytes, "big", signed=False)
                codes = json.loads(encoded_codes)
                labels[: len(codes), index] = codes
            topics = np.asarray(topic_hashes, dtype="<u8")
            associations = _topic_associations(
                (identity, json.loads(codes))
                for identity, codes in database.execute("SELECT identity, labels FROM packed ORDER BY key")
            )

    _write_deterministic_npz(output_path, keys=keys, labels=labels, topics=topics, **associations)
    return {
        "source_rows": source_rows,
        "distinct_work_subject_pairs": unique_work_subject_pairs,
        "distinct_works_with_subjects": unique_work_subjects,
        "indexed_works": work_count,
        "topics": len(vocabulary),
        "association_keys": len(associations["cue_keys"]),
        "source_sha256": source_digest,
        "output_bytes": output_path.stat().st_size,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Pinned Seattle Public Library checkout CSV")
    parser.add_argument("output", type=Path, help="New .npz path; existing files are never overwritten")
    args = parser.parse_args()
    print(json.dumps(build_library_subjects(args.source, args.output), indent=2))


if __name__ == "__main__":
    main()
