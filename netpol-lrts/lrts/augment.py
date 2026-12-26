"""Generate extra pairs by applying the 12 mutation operators to REAL (or seed) policy sets.
Clearly label them 'real-base + synthetic-edit' in any paper; never mix them silently with mined history.

  python -m lrts.augment --pairs data/pairs --out data/pairs_aug --per-base 6
"""
from __future__ import annotations

import argparse
import random

from netpolrts.mutations import MUTATIONS, mutate

from .emit import policy_doc
from .pairs import iter_pairs, write_pair
from .synth import build


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", default="data/pairs")
    ap.add_argument("--out", default="data/pairs_aug")
    ap.add_argument("--per-base", type=int, default=6)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    kinds = sorted(MUTATIONS)
    for pid, old, new, meta in iter_pairs(a.pairs):
        if meta.get("source") == "augmented":
            continue
        syn = build(new, new)  # base = the NEW policy set of a real/seed pair
        base = syn.cluster("new")
        made = 0
        for kind in rng.sample(kinds, len(kinds)):
            if made >= a.per_base:
                break
            try:
                mutated = mutate(base, kind, rng)
            except Exception:
                mutated = None
            if mutated is None or set(mutated.policies) == set(base.policies):
                continue
            docs_old = [policy_doc(p) for p in base.policies]
            docs_new = [policy_doc(p) for p in mutated.policies]
            write_pair(a.out, f"aug-{pid}-{kind}", docs_old, docs_new,
                       {"source": "augmented", "base_pair": pid, "operator": kind, "base_meta": meta})
            made += 1


if __name__ == "__main__":
    main()
