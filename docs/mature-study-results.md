# Descriptions of past reads and longer histories

**Keep v10 for both backends.** On 950 earlier reviewers, the challenger
retrieved more highly rated books but lost to controls that shuffled
ratings or ignored their values in the synopsis component. Both backends
stopped at validation. Neither opened its final test.

The [frozen protocol and reproduction commands](https://github.com/sgerner/bookward/blob/ba4a602e673414dba3ea014867e556a604c1acbd/docs/mature-study.md)
use the evaluator at that same commit. The experiment combined changes
to confidence and text matching with evidence from descriptions of up to
128 recent rated works. The v10 baseline used the full eligible history.

## Primary validation

Count later reviews in the first eight recommendations per reader.
High means four or five stars, low means one or two. Unreviewed titles
stay unjudged. Brackets give paired 95% bootstrap intervals for changes
from v10, resampling 95 shared inventories of ten readers.

| Measure | Local change | BGE-small change |
| --- | ---: | ---: |
| High hits | +0.0495 [0.0221, 0.0779] | +0.1663 [0.1253, 0.2053] |
| Peer-adjusted high hits | +0.0553 [0.0241, 0.0867] | +0.1823 [0.1392, 0.2267] |
| Unfamiliar-author high hits | +0.0295 [0.0053, 0.0537] | +0.0347 [0.0042, 0.0642] |
| Low hits | 0 [−0.0095, 0.0105] | +0.0200 [0.0074, 0.0337] |
| High-rating AUC (670 readers) | +0.00031 [−0.00377, 0.00407] | −0.00036 [−0.00738, 0.00658] |
| Low-avoidance AUC (388 readers) | −0.00329 [−0.00847, 0.00171] | −0.00787 [−0.01772, 0.00200] |

Local gained 47 high hits with no net change in lows. BGE-small gained
158 highs and 19 lows, exceeding the low-hit limit of 0.012 per reader.
Both low-avoidance intervals include zero. The protocol required
nonnegative point estimates even when the direction was uncertain.

Adding the synopsis component gained 26 local and 22 BGE-small high
hits over the adjustment alone. But shuffling the synopsis ratings
produced another 8 and 19 high hits respectively compared with real
ratings. Using choices alone produced another 4 and 12. Both AUCs
also favored each control over the actual ratings on both backends.
These observations weaken the case for rating-specific gains.

## Transfer validation

The same 1,056 additional readers were scored on each backend.
Each cell gives the change in total high / low / unfamiliar-author high
hits against v10. Positive low counts indicate more poor matches.

| Panel | Readers | Local | BGE-small |
| --- | ---: | ---: | ---: |
| Incomplete | 120 | +6 / 0 / +4 | +39 / +3 / +11 |
| Books | 136 | −2 / +2 / −3 | +14 / 0 / −2 |
| Books blocked | 136 | +6 / 0 / +7 | +34 / 0 / +18 |
| Kindle blocked | 664 | +81 / +1 / +25 | +407 / +15 / +72 |

These are retrospective pools. Blocked panels condition on later
inventory coverage. Amazon descriptions approximate verified synopses,
and the experiment simulated missing descriptions. Review histories
may differ from reading histories. Transfer results cannot override a
failed primary comparison.

## Large libraries

A separate exploratory local run with 1,090 development readers with
at least 250 ratings gained 163 high hits and 5 lows. Removing synopsis
evidence gained 174 highs and 7 lows instead. Among 234 readers with
at least 500 ratings the respective gains were 33 and 42 highs.
Only 22 readers reached 1,000 ratings. These reused samples do not
establish performance at that scale.

In a one-off CPU timing check, v10 profile preparation and local ranking
of 1,200 candidates took median times of 0.17, 0.24, 0.33 and 0.56
seconds at 25, 250, 1,000 and 2,000 ratings. Three timed repetitions
after warm-up gave identical scores at each size. Vectors were already
loaded. These measurements exclude embedding and request handling.
