# Bookward book reference

## Goodbooks-10k

`goodbooks-v1.npz` and `choice-v1.npz` are data works adapted from
[Goodbooks-10k v1.0](https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0)
by Zygmunt Zając. The [source data](https://github.com/zygmuntz/goodbooks-10k/blob/master/LICENSE)
and these adaptations are licensed under
[Creative Commons Attribution-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-sa/4.0/).

Bookward selected a training subset of readers, normalized title and primary
author identities, checked edition ISBNs, selected topic tags for discovery, estimated regularized
rating offsets, and compressed co-reading and rating patterns into quantized
factors, audience weights and a short list of links per book. No individual
reader IDs or rating histories are included. The original authors do not
endorse Bookward. The reference is supplied without warranties.

The second archive adds quantized pairwise choice factors, aggregate
rating effects and fitted coefficients for selection, positive ratings
and avoiding low ratings. These use disjoint training and development
readers. Rebuild the files with `engine/scripts/build_book_reference.py`
and `engine/scripts/build_reader_model.py`.

## Open Library

`open-library-v1.npz` derives from the November 30, 2026
[Open Library dumps](https://openlibrary.org/developers/dumps) provided by
Internet Archive and Open Library contributors. See their
[catalog data guidance](https://openlibrary.org/help/faq/using) and
[licensing statement](https://openlibrary.org/developers/licensing).

Bookward selects works with public catalog activity and records hashed
title and author keys, work IDs, ambiguity flags, subject codes, length
bands, imprint codes and links aggregated across distinct public list
creators. It omits individual lists, creator identities, ratings, reading
logs, cover art, descriptions and book text. The aggregate index provides
metadata for matching books and makes no claims about rights in the books
themselves. Rebuild it with `engine/scripts/build_open_catalog.py`.
