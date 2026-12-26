"""Turn labeled pair files (data/labels/<cni>/*.json) into one features table (CSV).

  python -m lrts.dataset --labels data/labels --out data/dataset.csv
Targets:  mismatch  = CNI's observed NEW verdict != spec's NEW verdict
          manifested = CNI agreed with the spec before the change but not after (the fault the update exposed)
"""
from __future__ import annotations

import argparse
import glob
import json
import os

import pandas as pd

from netpolrts.model import Cluster, Pod, labels
from netpolrts.loader import load_docs

from .features import row_features


def cluster_from_meta(m: dict, which: str) -> Cluster:
    c = load_docs(m["old_docs"] if which == "old" else m["new_docs"])
    c.namespaces = {ns: labels(l) for ns, l in m["namespaces"].items()}
    c.pods = [Pod(p["ns"], p["name"], labels(p["labels"]), p["ip"], tuple((n, num, "TCP") for n, num in p["ports"]))
              for p in m["pods"]]
    return c


def build(labels_dir: str, allow_simulated: bool = False) -> pd.DataFrame:
    frames = []
    for path in sorted(glob.glob(os.path.join(labels_dir, "*", "*.json"))):
        with open(path) as f:
            m = json.load(f)
        if m.get("simulated") and not allow_simulated:
            continue
        old, new = cluster_from_meta(m, "old"), cluster_from_meta(m, "new")
        feats = row_features(old, new, m["rows"], m["cni"])
        df = pd.DataFrame(feats)
        df["pair"], df["cni"], df["simulated"] = m["pair"], m["cni"], bool(m.get("simulated"))
        df["converge_s"] = m.get("converge_s")
        r = pd.DataFrame(m["rows"])
        df["mismatch"] = (r["obs_new"] != r["spec_new"]).astype(int).values
        df["manifested"] = ((r["obs_old"] == r["spec_old"]) & (r["obs_new"] != r["spec_new"])).astype(int).values
        frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default="data/labels")
    ap.add_argument("--out", default="data/dataset.csv")
    ap.add_argument("--allow-simulated", action="store_true", help="smoke tests only")
    a = ap.parse_args()
    df = build(a.labels, a.allow_simulated)
    if df.empty:
        raise SystemExit("no labeled data found")
    df.to_csv(a.out, index=False)
    print(f"{len(df)} probe rows, {df['pair'].nunique()} pairs, CNIs={sorted(df['cni'].unique())}, "
          f"mismatch rate={df['mismatch'].mean():.4f}, manifested={int(df['manifested'].sum())}")


if __name__ == "__main__":
    main()
