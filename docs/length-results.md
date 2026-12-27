# Page counts improved recovery but missed the accuracy criteria

Bookward keeps the existing ranking policy. A separate preference for book
length failed two of the [preregistered checks](length-study.md). We stopped
after validation and left the Amazon test split and the Book-Crossing
transfer check unopened for this study. The existing length buckets in
the library subject index are unchanged.

The main comparison covered 2,528 readers. Adding the proposed score put
**69 more four- or five-star books** and **five more one- or two-star books**
in their first eight recommendations. It also recovered 65 more highly
rated books by authors absent from the reader's history. These totals
describe later reviews in a shared pool of 64 books. Only eight books in
each pool have ratings from the reader. The remaining 56 are unknown.

## Validation results

Each arrow goes from v10 to the length adjustment. The last row is a
separate safety check. Each inventory-exclusion group favors readers whose
later choices seldom appeared in a 2019 review inventory.

| Panel | Readers | Eligible for adjustment | First-eight slots replaced | High hits | Low hits | High hits by new authors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Books | 1,008 | 1,002 | 760 | 2,367 → 2,404 | 149 → 147 | 1,540 → 1,574 |
| Kindle, inventory exclusion | 1,520 | 1,520 | 1,100 | 4,645 → 4,677 | 130 → 137 | 2,031 → 2,062 |
| Books, inventory exclusion | 440 | 438 | 316 | 1,138 → 1,143 | 70 → 70 | 819 → 826 |

The decision gives the first two panels equal weight. Intervals use 2,000
paired bootstrap samples of entire eight-reader groups. High AUC measures
how often a reader's four- or five-star book outranks a lower-rated book,
counting a tie as half. Avoid-low AUC puts the boundary above two stars.

| Change against v10 | Equal-panel mean | 95% interval |
| --- | ---: | ---: |
| High hits per page | +0.02888 | +0.01154 to +0.04687 |
| High hits after subtracting peer exposure | +0.03208 | +0.01248 to +0.05186 |
| High AUC | +0.00290 | −0.00186 to +0.00741 |
| Avoid-low AUC | +0.00293 | −0.00347 to +0.00897 |

Two findings prevented adoption.

1. **The high AUC interval included zero.** The point estimate exceeded
   the required +0.002, but the lower bound had to be positive. Only 564
   Books and 550 Kindle readers supplied both classes of ratings.
2. **Books missed the avoid-low margin.** Among the 372 Books readers who
   supplied both classes, avoid-low AUC fell from 0.58472 to 0.57915.
   The change was −0.00557 [−0.01307, +0.00157]. Its point estimate had
   to be at least −0.005. Kindle gained +0.01143 [+0.00136, +0.02191]
   across 302 such readers. Fewer lows appearing in the Books top eight
   can coexist with worse ordering among the eight rated choices.

## What the controls show

The reader's own lengths beat a peer's lengths by +0.06730 high hits per
page [+0.04670, +0.08825]. The version using lengths alone recovered
slightly more high hits than the version also using ratings. Adding ratings
changed high hits by −0.00774 [−0.01832, +0.00346] and high AUC by +0.00056
[−0.00300, +0.00391]. Against eight rating shuffles, the high AUC difference
was +0.00047 [−0.00279, +0.00379]. The evidence is stronger for which
lengths people choose than for which lengths they enjoy.

Page counts were unusually complete, covering 62,048 of 64,512 Books
positions and 95,976 of 97,280 Kindle positions. Randomly hiding about
half the counts reduced high-hit gains to +0.00397 in Books and +0.00488
in Kindle. No coverage check crossed the 0.15-slot limit for a shift in
exposure toward or away from books with counts. The stress checks use
one fixed mask each. The catalog postdates the reviews and the panels
select for review activity. The intervals do not cover development tuning
or repeated books across groups.

## Reproduction

Run only the [validation steps](length-study.md#reproduction) at
[759adcf3](https://github.com/sgerner/bookward/commit/759adcf331e1f355016ac9725e74360ddfd73052).
The code fingerprint was
`d8d00ee3356ce08023c5690fc5ee824f0efe34ae943e4c39fb085df4f3abab68`
with NumPy 2.5.5, SciPy 1.18.1 and scikit-learn 1.10.0. The decision
command exits with status 1 because validation failed.
