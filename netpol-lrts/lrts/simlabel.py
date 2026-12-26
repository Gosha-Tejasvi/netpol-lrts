"""SMOKE-TEST ONLY: produce labels from the *simulated* evaluator so the downstream pipeline
(features -> dataset -> train) can be exercised without a cluster. Never report these numbers.

  python -m lrts.simlabel --pairs data/pairs --out out_sim --bugs named_port,overlap_last_wins
"""
from __future__ import annotations

import argparse
import json
import os

from netpolrts.semantics import Evaluator

from .pairs import iter_pairs
from .synth import build


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", default="data/pairs")
    ap.add_argument("--out", default="out_sim")
    ap.add_argument("--bugs", default="named_port,overlap_last_wins,endport,ipblock_pod")
    a = ap.parse_args()
    profiles = {"sim-a": (), "sim-b": tuple(b for b in a.bugs.split(",") if b)}
    for cni, bugs in profiles.items():
        os.makedirs(os.path.join(a.out, cni), exist_ok=True)
        for pid, old, new, meta in iter_pairs(a.pairs):
            syn = build(old, new)
            if not syn.old_docs or not syn.new_docs:
                continue
            co, cn = syn.cluster("old"), syn.cluster("new")
            eo, en = Evaluator(co), Evaluator(cn)
            fo, fn = Evaluator(co, bugs), Evaluator(cn, bugs)
            rows = []
            n = len(co.pods)
            for i in range(n):
                for j in range(n):
                    if i == j:
                        continue
                    for port in syn.ports:
                        rows.append({"s": i, "d": j, "port": port,
                                     "spec_old": eo.allowed(co.pods[i], co.pods[j], port, "TCP"),
                                     "spec_new": en.allowed(cn.pods[i], cn.pods[j], port, "TCP"),
                                     "obs_old": fo.allowed(co.pods[i], co.pods[j], port, "TCP"),
                                     "obs_new": fn.allowed(cn.pods[i], cn.pods[j], port, "TCP")})
            ips = {(p.namespace, p.name): p.ip for p in cn.pods}
            res = {"pair": pid, "cni": cni, "simulated": True, "namespaces": syn.namespaces,
                   "pods": [{**p, "ip": ips[(p["ns"], p["name"])]} for p in syn.pods],
                   "old_docs": syn.old_docs, "new_docs": syn.new_docs, "converge_s": None,
                   "dropped": syn.dropped, "rows": rows}
            with open(os.path.join(a.out, cni, pid + ".json"), "w") as f:
                json.dump(res, f)


if __name__ == "__main__":
    main()
