# Short reading histories with both print and Kindle reviews

Keep v10 for local exact-word matching and BGE-small. The extra matches
helped retrieve later choices. Neither backend passed the complete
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
The BGE-small test partition remains unopened. The two validation rows
use the same readers.
