# Bookward book reference

`goodbooks-v1.npz` is a separate data work adapted from
[Goodbooks-10k v1.0](https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0)
by Zygmunt Zając. The [source data](https://github.com/zygmuntz/goodbooks-10k/blob/master/LICENSE)
and this adaptation are licensed under
[Creative Commons Attribution-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-sa/4.0/).

Bookward selected a training subset of readers, normalized title and primary
author identities, checked edition ISBNs, selected topic tags for discovery, estimated regularized
rating offsets, and compressed co-reading and rating patterns into quantized
factors, audience weights and a short list of links per book. No individual
reader IDs or rating histories are included. The original authors do not
endorse Bookward. The reference is supplied without warranties.

To reproduce the adaptation, see `engine/scripts/build_book_reference.py`.
