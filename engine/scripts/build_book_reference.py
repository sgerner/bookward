#!/usr/bin/env python3
"""Build the offline book factors from Goodbooks-10k v1.0. Never reads a Bookward database."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterator
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from scipy.linalg import cho_factor
from scipy.linalg.lapack import spotri
from scipy.sparse import csr_matrix
from sklearn.decomposition import TruncatedSVD
from sklearn.preprocessing import normalize
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE), str(ENGINE / "scripts")]

from afterword_engine.identity import book_identity, derive_series_metadata
from goodbooks_data import books, edition_topics, partition, verify_file


def training_data(directory: Path) -> np.ndarray:
    votes = np.loadtxt(
        verify_file(directory, "ratings.csv"), dtype=np.int32, delimiter=",", skiprows=1
    )
    allowed = np.array([partition(str(i)) == "train" for i in range(votes[:, 0].max() + 1)])
    return votes[allowed[votes[:, 0]]]


def approval_weights(ratings: np.ndarray) -> np.ndarray:
    """A neutral rating weakly indicates interest, a low rating is no endorsement."""
    return np.where(ratings >= 4, 1.0, np.where(ratings == 3, 0.35, 0.0))


def ease_rows(interactions: csr_matrix) -> Iterator[np.ndarray]:
    """Fit a zero-diagonal ridge model. Each column predicts a book from the others."""
    size = interactions.shape[1]
    transposed = interactions.T.tocsr()
    gram = np.empty((size, size), dtype=np.float32, order="F")
    for start in range(0, size, 256):
        block = transposed[start:start + 256] @ interactions
        gram[:, start:start + 256] = block.toarray().T
    gram.flat[::size + 1] += 125
    # Invert in place, keeping memory bounded to one dense matrix during the fit.
    factor, _ = cho_factor(gram, overwrite_a=True)
    inverse, info = spotri(factor, overwrite_c=True)
    if info:
        raise ValueError("Could not fit co-reading model")
    diagonal = inverse.diagonal().copy()
    for i in range(size):
        # The LAPACK result stores only the upper triangle.
        row = np.concatenate((inverse[:i, i], inverse[i, i:]))
        weights = -row / diagonal
        weights[i] = 0
        yield weights


def fit_links(interactions: csr_matrix, limit: int = 24) -> tuple[np.ndarray, np.ndarray]:
    """Keep only a short list of directed associations per seed for production."""
    size = interactions.shape[1]
    limit = min(limit, size - 1)
    indices = np.empty((size, limit), dtype="<u2")
    strengths = np.empty((size, limit), dtype=np.uint8)
    for i, weights in enumerate(ease_rows(interactions)):
        weights[i] = -np.inf
        best = np.argsort(-weights, kind="stable")[:limit]
        indices[i] = best
        # A square-root scale retains precision for weaker links.
        strengths[i] = np.rint(255 * np.sqrt(np.clip(weights[best], 0, 1))).astype(np.uint8)
    return indices, strengths


def fit_audience(
    readers: np.ndarray, items: np.ndarray, errors: np.ndarray, choice: np.ndarray,
) -> np.ndarray:
    """Learn which readers rate each work above or below its public offset.

    Represent the audience by the other works on each reader's shelves.
    Center each regression on the book's own audience, so an ordinary
    reader of the book gets no further adjustment to its offset.
    """
    size, width = choice.shape
    shelves = csr_matrix(
        (np.ones(len(items)), (readers, items)), shape=(int(readers.max()) + 1, size),
    )
    histories = shelves @ choice
    order = np.argsort(items, kind="stable")
    boundaries = np.r_[0, np.cumsum(np.bincount(items, minlength=size))]
    penalty = 40 * np.eye(width)
    out = np.zeros((size, width + 1))
    for i in range(size):
        rows = order[boundaries[i]:boundaries[i + 1]]
        if not len(rows):
            continue
        # Remove the target before normalizing every reader vector.
        x = normalize(histories[readers[rows]] - choice[i])
        center = x.mean(axis=0)
        x -= center
        weights = np.linalg.solve(x.T @ x + penalty, x.T @ errors[rows])
        out[i, :-1] = weights
        out[i, -1] = -center @ weights
    return out


def fit_factors(votes: np.ndarray, size: int) -> dict[str, np.ndarray]:
    """Use observed votes for offsets and two distinct low-rank item representations."""
    _, readers, reader_counts = np.unique(votes[:, 0], return_inverse=True, return_counts=True)
    items = votes[:, 1] - 1
    ratings = votes[:, 2].astype(np.float64)
    counts = np.bincount(items, minlength=size)
    mean = ratings.mean()
    # Alternating ridge fits avoid treating an enthusiastic audience as an
    # unusually good work. Shrink items supported by fewer ratings more.
    offsets = np.zeros(size)
    for _ in range(8):
        reader_offsets = np.bincount(readers, ratings - mean - offsets[items]) / (reader_counts + 4)
        offsets = np.bincount(
            items, ratings - mean - reader_offsets[readers], minlength=size
        ) / (counts + 15)
    errors = ratings - mean - reader_offsets[readers] - offsets[items]

    def factors(values, start, width):
        interactions = csr_matrix(
            (values / np.sqrt(counts[items] + 10), (readers, items)),
            shape=(len(reader_counts), size), dtype=np.float32,
        )
        svd = TruncatedSVD(n_components=96, n_iter=8, random_state=2612).fit(interactions)
        selected = slice(start, start + width)
        vectors = normalize(svd.components_[selected].T * svd.singular_values_[selected])
        return np.rint(vectors * 127).astype(np.int8)

    links, strengths = fit_links(csr_matrix(
        (approval_weights(ratings), (readers, items)), shape=(len(reader_counts), size), dtype=np.float32,
    ))
    # Remove the leading co-reading dimension, which mostly encodes popularity.
    choice = factors(np.ones_like(errors), 1, 64)
    audience = fit_audience(readers, items, errors, choice.astype(np.float64) / 127)
    return {
        "counts": counts.astype("<i4"),
        "offsets": np.rint(offsets * 1000).astype("<i2"),
        "links": links,
        "strengths": strengths,
        "choice": choice,
        "audience": np.rint(audience * 100).clip(-127, 127).astype(np.int8),
        "residual": factors(errors, 0, 32),
    }


def reference_data(directory: Path) -> tuple[list, np.ndarray]:
    records = []
    topics = edition_topics(directory)
    for book_id, edition, title, author, isbn in books(directory):
        if book_id != len(records) + 1:
            raise ValueError("Book IDs must be contiguous and start at one")
        volume = derive_series_metadata(title).series_volume
        records.append([title, author, book_identity(title, author), volume, topics.get(edition, []), isbn])
    votes = training_data(directory)
    # Discard ambiguous identities and very thin items before fitting either matrix.
    frequencies = Counter(record[2] for record in records)
    editions = Counter(record[5] for record in records)
    for record in records:
        if editions[record[5]] > 1:
            record[5] = ""
    support = np.bincount(votes[:, 1], minlength=len(records) + 1)
    keep = np.array([False] + [
        frequencies[key] == 1 and support[i] >= 25
        for i, (_, _, key, _, _, _) in enumerate(records, start=1)
    ])
    records = [record for i, record in enumerate(records, start=1) if keep[i]]
    votes = votes[keep[votes[:, 1]]]
    votes[:, 1] = np.cumsum(keep)[votes[:, 1]]
    return records, votes


def build(directory: Path, target: Path) -> None:
    records, votes = reference_data(directory)
    with threadpool_limits(limits=1):
        arrays = fit_factors(votes, len(records))
    metadata = {
        "source": "Goodbooks-10k v1.0 by Zygmunt Zając",
        "url": "https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0",
        "license": "https://creativecommons.org/licenses/by-sa/4.0/",
        "changes": "Selected readers, normalized titles and authors, checked ISBNs, selected topics, fitted offsets, factors, audience weights and links.",
        "readers": len(np.unique(votes[:, 0])),
        "books": records,
    }
    wire = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode()
    with target.open("xb") as handle:
        np.savez_compressed(handle, metadata=np.frombuffer(wire, dtype=np.uint8), **arrays)
    print(f"{len(records)} books from {metadata['readers']} readers and {len(votes)} votes")
    print(f"SHA-256 {hashlib.sha256(target.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Directory with the extracted Goodbooks CSV files")
    parser.add_argument("output", type=Path, help="New .npz file, alongside a copy of reference/NOTICE.md")
    args = parser.parse_args()
    build(args.directory, args.output)
