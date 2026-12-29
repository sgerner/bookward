# Short reading histories with both print and Kindle reviews

Keep v10 for all four configurations. The extra matches
helped retrieve later choices. No configuration passed the complete
[predeclared comparison](https://github.com/sgerner/bookward/blob/140d00a1957d9819d195607316b2fd65174b45e1/docs/dual-format-study.md).

The table counts changes from v10 in the first eight recommendations
for the primary group. High means four or five stars and low means one
or two stars. Unreviewed books remain unjudged. The unfamiliar-author
column counts a subset of the high-rated picks on the same page.

| Backend | Phase | Readers | Extra high | Extra low | Extra high by unfamiliar authors |
|---|---|---:|---:|---:|---:|
| Local | Validation | 34,740 | 1,958 | 145 | 1,480 |
| Local | Test | 105,420 | 6,093 | 382 | 4,669 |
| BGE-small | Validation | 34,740 | 3,237 | 134 | 1,145 |
| Qwen 0.6B | Validation | 34,740 | 2,686 | 162 | 1,235 |
| Qwen 4B | Validation | 34,740 | 2,257 | 149 | 1,060 |

**Local** passed validation. On test the largest improvement in either
preference AUC over rotated ratings was 0.001997, just below the required
0.002. More importantly, in the sparse metadata check, the ability to
rank other reviewed books above low-rated ones fell from 0.58194 to
0.56791 among 1,318 readers with both kinds of ratings. The paired 95%
interval for that change was −0.02742 to −0.00155. That independently
rules out adoption.

**BGE-small** stopped at validation. Compared with the same method using
rotated ratings, the change in high-rating AUC was −0.00128 and the change
in low-rating avoidance AUC was −0.00024. Both intervals included zero.
The BGE-small test partition remains unopened. All four validation rows
use the same readers.

**Qwen 0.6B** gained 0.001850 in high-rating AUC and 0.001759 in
low-avoidance AUC over rotated ratings. Both intervals included zero
and neither estimate reached the required 0.002.

**Qwen 4B** cleared the rotated-rating threshold but lost 0.00504 in
low-avoidance AUC against v10 among 4,264 readers. The paired 95%
interval was −0.01351 to +0.00350. This leaves uncertainty about the
direction of the effect, but both the estimate and the lower bound
fell below the allowed margins of −0.003 and −0.012 respectively.

Neither Qwen configuration advanced to test. This experiment concerns
personalized ranking with two to six ratings. The separate
[Find Similar evaluation](semantic-retrieval-results.md) uses a book
chosen by the reader as its query and has its own adoption criteria.
To reproduce these results use the evaluator and protocol at the
linked frozen commit.
