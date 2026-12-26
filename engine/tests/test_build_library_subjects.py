"""The Seattle subject candidate contains deterministic, subject-only keys."""

import csv
import hashlib
from pathlib import Path
import sys

import numpy as np
import pytest

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import build_library_subjects as builder
from afterword_engine.identity import book_identity
from afterword_engine.open_catalog import catalog_key


FIELDS = (
    "usageclass", "checkouttype", "materialtype", "checkoutyear", "checkoutmonth",
    "checkouts", "title", "subjects", "creator", "publisher", "publicationyear", "isbn",
)
COMMON_SUBJECTS = "Fantasy, History, Mystery, Romance, Science Fiction, Poetry, Comics"


def _row(**values):
    return {
        "usageclass": "Physical",
        "checkouttype": "Horizon",
        "materialtype": "BOOK",
        "checkoutyear": "2006",
        "checkoutmonth": "1",
        "checkouts": "1",
        "title": "An Example",
        "subjects": COMMON_SUBJECTS,
        "creator": "Writer, Ada",
        "publisher": "Example Press",
        "publicationyear": "2000",
        "isbn": "",
        **values,
    }


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_identification_rejects_unknown_creators_and_preserves_title_series():
    work = builder.identify_work(
        "The Saga Series: A Second Journey / selected by a librarian",
        "Journey, J. R., 2018",
        "BOOK",
    )

    assert work == book_identity("The Saga Series: A Second Journey", "J. R. Journey")
    assert "the saga series a second journey" in work
    assert builder.identify_work("A Book", "", "BOOK") is None
    assert builder.identify_work("", "Writer, Ada", "BOOK") is None
    assert builder.identify_work("A Book", "Unknown", "EBOOK") is None
    assert builder.identify_work("A Book", "Various Authors", "AUDIOBOOK") is None
    assert builder.identify_work("A Book", "Writer, Ada, Smith", "BOOK") is None
    assert builder.identify_work("A Book", "Writer", "DVD") is None


def test_subject_normalization_filters_formats_and_keeps_capped_order():
    subjects = builder.normalize_subjects(
        "Fantasy, General, Fiction, Large print, Ebooks, New York Times bestsellers, "
        "Graphic novels, History"
    )

    assert subjects == ("fantasy", "comics", "history")
    assert builder.normalize_subjects(", ".join(f"Topic {n:02d}" for n in range(25))) == tuple(
        f"topic {n:02d}" for n in range(20)
    )


@pytest.mark.parametrize(
    ("material", "year", "month", "expected"),
    [
        ("BOOK", "2005", "3", False),
        ("BOOK", "2005", "4", True),
        ("EBOOK", "2019", "12", True),
        ("AUDIOBOOK", "2020", "1", False),
        ("DVD", "2010", "4", False),
        ("BOOK", "2010", "13", False),
    ],
)
def test_checkout_window_and_material_types(material, year, month, expected):
    assert builder.eligible_checkout_row(
        {"materialtype": material, "checkoutyear": year, "checkoutmonth": month}
    ) is expected


def _fixture_rows():
    rows = []
    for index in range(20):
        material = ("BOOK", "EBOOK", "AUDIOBOOK")[index % 3]
        creator = f"Writer {index:02d}, Ada" if material == "BOOK" else f"Ada Writer {index:02d}"
        title = f"The Long Series: Volume {index + 1}"
        row = _row(
            materialtype=material,
            checkoutyear="2005",
            checkoutmonth="4",
            title=title,
            creator=creator,
        )
        rows.extend((row, {**row, "checkoutyear": "2019", "checkoutmonth": "12", "checkouts": "9000"}))
        if index == 0:
            rows.append(
                {
                    **row,
                    "checkoutyear": "2015",
                    "checkoutmonth": "7",
                    "subjects": "Rare Topic, Fantasy",
                    "checkouts": "999999",
                }
            )
    rows.extend(
        (
            _row(title="", creator="Writer, Ada"),
            _row(title="Missing creator", creator=""),
            _row(title="Unknown creator", creator="Unknown"),
            _row(title="Non book", materialtype="MUSIC"),
            _row(title="Too early", checkoutyear="2005", checkoutmonth="3"),
            _row(title="Too late", checkoutyear="2020", checkoutmonth="1"),
            _row(title="Only one work", subjects="Rare Topic"),
        )
    )
    return rows


def test_build_is_sorted_subject_only_deduplicated_and_byte_deterministic(tmp_path):
    rows = _fixture_rows()
    first_source = tmp_path / "first.csv"
    second_source = tmp_path / "second.csv"
    first_output = tmp_path / "first.npz"
    second_output = tmp_path / "second.npz"
    _write_csv(first_source, rows)
    _write_csv(second_source, [*reversed(rows), {**rows[0], "checkoutyear": "2018", "checkoutmonth": "6"}])

    first = builder.build_library_subjects(
        first_source, first_output, expected_source_sha256=_digest(first_source)
    )
    second = builder.build_library_subjects(
        second_source, second_output, expected_source_sha256=_digest(second_source)
    )

    assert first_output.read_bytes() == second_output.read_bytes()
    assert first["indexed_works"] == 20
    assert first["distinct_works_with_subjects"] == 21
    assert first["distinct_work_subject_pairs"] == 22
    assert first["source_rows"] == 42
    assert second["source_rows"] == first["source_rows"] + 1
    with np.load(first_output, allow_pickle=False) as archive:
        assert archive.files == ["keys", "labels", "topics", "cue_keys", "cue_labels", "cue_weights"]
        keys, labels, topics = archive["keys"], archive["labels"], archive["topics"]
        assert keys.dtype == np.dtype("<u8")
        assert labels.dtype == np.dtype("<u2")
        assert topics.dtype == np.dtype("<u8")
        assert labels.shape == (6, 20)
        assert np.all(keys[:-1] <= keys[1:])
        assert labels[:, 0].tolist() == [2, 3, 4, 6, 7, 5]
        assert topics.tolist() == [
            catalog_key(topic)
            for topic in ("comics", "fantasy", "history", "mystery", "poetry", "romance", "science fiction")
        ]
        assert catalog_key("rare topic") not in topics
        expected_keys = sorted(
            catalog_key(
                builder.identify_work(
                    f"The Long Series: Volume {index + 1}",
                    f"Writer {index:02d}, Ada" if index % 3 == 0 else f"Ada Writer {index:02d}",
                    ("BOOK", "EBOOK", "AUDIOBOOK")[index % 3],
                )
            )
            for index in range(20)
        )
        assert keys.tolist() == expected_keys

    with pytest.raises(FileExistsError):
        builder.build_library_subjects(
            first_source, first_output, expected_source_sha256=_digest(first_source)
        )


def test_checksum_mismatch_stops_before_writing_output(tmp_path):
    source = tmp_path / "small.csv"
    output = tmp_path / "bad.npz"
    _write_csv(source, [_row()])

    with pytest.raises(ValueError, match="checksum mismatch"):
        builder.build_library_subjects(source, output, expected_source_sha256="0" * 64)
    assert not output.exists()


@pytest.mark.parametrize("collision", ("work", "topic"))
def test_hash_collisions_are_rejected_before_output(monkeypatch, tmp_path, collision):
    source = tmp_path / "collision.csv"
    output = tmp_path / "collision.npz"
    _write_csv(source, _fixture_rows())
    real_catalog_key = builder.catalog_key

    def collide(value):
        is_work = "\x1f" in value
        if (collision == "work" and is_work) or (collision == "topic" and not is_work):
            return 17
        return real_catalog_key(value)

    monkeypatch.setattr(builder, "catalog_key", collide)
    match = "canonical work key" if collision == "work" else "subject hash"
    with pytest.raises(ValueError, match=match):
        builder.build_library_subjects(source, output, expected_source_sha256=_digest(source))
    assert not output.exists()

def test_associations_require_several_distinct_books_and_lift_over_other_titles():
    source = [(f"Volume {i}\x1fB. Writer {i}", [1]) for i in range(100)]
    source.extend((f"Unicorn adventure {i}\x1fWillow Pool", [1, 2]) for i in range(8))
    source.extend((f"Seahorse {i}\x1fBrief Series", [3]) for i in range(2))
    values = builder._topic_associations(source)
    other = builder._topic_associations(reversed(source))
    assert all(np.array_equal(array, other[key]) for key, array in values.items())
    keys = values["cue_keys"].tolist()
    assert catalog_key("author:Willow Pool") in keys
    assert catalog_key("word:unicorn") in keys
    assert catalog_key("word:seahorse") not in keys
    assert catalog_key("author:Brief Series") not in keys
    assert set(values["cue_labels"].reshape(-1)) == {0, 2}
    assert np.array_equal(values["cue_labels"] != 0, values["cue_weights"] > 0)
