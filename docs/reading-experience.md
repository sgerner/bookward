# Experimental reading-experience cues

`afterword_engine.reading_experience` is an offline building block. It does not
change Bookward scores or call a provider. An earlier synopsis-based pilot
[failed its frozen source coverage gate](recommendation-experiments.md#reading-experience-source-pilot-2026-10-02)
and was not adopted. These revised cues and weights have not established an
improvement in reader satisfaction. Source-quality auditing, leakage-safe
held-out comparisons and independent readers are needed before enabling them.

The extractor recognizes a short fixed vocabulary for pacing, prose,
complexity, character or plot focus, tone and mood, depth, and narrative
structure. Recorded `pace` and canonical `moods` have the strongest provenance;
exact catalog subject labels are weaker, and explicit phrases in description
copy are weaker still. The output maps each cue to `recorded`, `subject`, or
`description`; it contains no source text. Description copy is treated as
marketing, not a verified fact. Explanations say when catalog descriptions
contribute. A caller must establish that metadata belongs to the book and
omit descriptions from unreliable or mismatched sources; the extractor cannot
verify identity or the claims in copy.

Unknown fields, private notes and reviews, generic praise, genres alone,
unrecognized labels, negated or uncertain clauses, quotations, questions and
contradictory cues contribute nothing. A recorded pace takes precedence over
conflicting catalog copy. Mood is not an inferred preference on its own. The
extractor is deliberately literal and can miss valid descriptors or misread
language; it is not a general language understanding system. It does not infer
endings or twists and does not include source snippets in explanations.

For each distinct history row, ratings of 4–5 contribute positive evidence and
ratings above zero through 2.5 contribute negative evidence. Neutral, missing,
invalid and excluded ratings do not. A direct review-dimension rating, when
present for the cue, replaces the overall rating for that cue, including when
the direct rating is neutral. Taste-affecting DNF feedback contributes only to
an explicitly recorded pace cue for `pacing`, or a prose/complexity cue for
`writing_style`; situational and unspecified reasons do not imply an opposite
preference. The reason says a reader disliked the experience, not that all
similar books will be disliked.

At least two distinct observations for a cue are required. Source weights are
1.0 for recorded fields, 0.65 for catalog subjects and 0.4 for description;
matching signed evidence is shrunk by six neutral prior observations and
scaled by candidate source reliability. Matched cue contributions are averaged
and bounded to four score points. This is an intentionally small heuristic,
not a calibrated estimate. Conflicting positive and negative evidence can
cancel. Existing subject, text, feedback and contrast models may already
capture overlapping information, so evaluate the combined score and ablations
before adding it; do not count the same DNF separately without a deliberate
comparison.

```python
from afterword_engine.reading_experience import ExperienceProfile, extract_experience

# Inputs are already identity-verified, deduplicated and available at scoring time.
profile = ExperienceProfile.from_history(history_rows)
candidate_cues = extract_experience(candidate)
result = profile.adjustment_from_cues(candidate_cues, excluded_ids=target_read_ids)
print(result.points, result.explanation)  # explanation may be None
snapshot = profile.to_dict()
restored = ExperienceProfile.from_dict(snapshot)
assert restored.adjustment_from_cues(candidate_cues, excluded_ids=target_read_ids) == result
```

`from_history` expects stable unique `id` values and drops repeated IDs rather
than counting them twice. Callers must deduplicate different IDs for the same
work and pass all IDs for the target as `excluded_ids` during historical
scoring. Caller-supplied rows must be restricted to evidence available at the
score timestamp; in particular, future ratings, later edits and later DNF
reasons must not leak into historical replays. Candidate cue maps and the
versioned profile dictionary can be serialized for replay without catalog text.
They still contain private reader IDs and preference signals and must be
protected and deleted with the associated evidence. The module does not persist
any data. Changing the cue vocabulary or weights requires versioning replay
artifacts and preserving the original policy.

## Public Books and Kindle coverage check

A follow-up measured the extractor on the public Books and Kindle
**development and validation** samples. It used every trial and the existing
40-book candidate pools. The command rebuilds these samples from the
[pinned Amazon releases](reader-ranking.md#reproduction) and reports the
input checksums. It never evaluates test outcomes or contacts a provider.

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/evaluate_experience_coverage.py \
  "$AMAZON" > "$OUT/experience-coverage.json"
```

Counts below are reader-work or candidate-pool occurrences, not distinct
catalog works. `Trial.rows` supplies the served comparison: rated history
subjects but no history descriptions, and candidate subjects and descriptions.
The diagnostic adds available catalog descriptions to history; those descriptions
are not guaranteed to have been available at the historical decision time. It
is an upper-bound availability probe, not a valid historical deployment replay.
The public samples do not contain direct reader mood, pace, review-dimension or
DNF feedback for this test.

| Sample | Readers | History descriptions / works, diagnostic | Candidate descriptions / candidates | Candidate subject cues | Candidate description cues | Diagnostic readers with a repeated history cue |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Books development | 131 | 1,084 / 1,310 | 4,099 / 5,240 | 0 | 6 | 1 |
| Books validation | 172 | 1,378 / 1,720 | 5,316 / 6,880 | 0 | 4 | 0 |
| Kindle development | 682 | 5,317 / 6,820 | 18,413 / 27,280 | 0 | 55 | 0 |
| Kindle validation | 634 | 4,915 / 6,340 | 17,168 / 25,360 | 0 | 43 | 0 |

There were **zero candidate-to-history cue matches and zero nonzero
adjustments** in all four samples, in both modes; every candidate abstained.
The diagnostic found history cues on 2, 2, 13 and 12 work occurrences
respectively, but only the first sample contained any reader with two supported
history occurrences of a cue. No reader had opposing signed feedback for the
same cue. The supplied candidate subjects were present for 5,130, 6,728, 27,280
and 25,360 occurrences respectively, yet none contained an accepted exact
subject cue.

The raw description phrase scan found 88, 109, 765 and 668 candidate
occurrences respectively. Of those, 82, 105, 710 and 625 had no accepted
**description-only** cue. Raw mutually conflicting phrase-family matches
occurred in 0, 0, 3 and 3 occurrences. These are diagnostic pattern counts,
not manually verified true or false descriptions: context, negation, quotations,
ambiguity and the extractor's strict phrase rules can all affect acceptance.
Catalog prose remains an unverified claim.

The evidence is insufficient for a useful high/low-rating comparison: all
adjustments were zero, including under the optimistic diagnostic enrichment.
Keep the module off by default. These samples do not rule out value from direct
reader fields or different verified sources, but further source-quality and
coverage work is needed before a prospective or independent-reader utility
study. Do not relax the extractor merely to improve these coverage counts.
