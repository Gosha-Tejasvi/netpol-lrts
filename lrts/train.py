"""Train and evaluate probe-risk ranking models.

  python -m lrts.train --data data/dataset.csv --out results [--target mismatch] [--loco]

Evaluation = for every held-out policy change (pair), rank all its candidate probes by predicted risk and
measure how early the real CNI mismatches are found:
  recall@budget : share of mismatching probes inside the first k probes, k = size of the rule-based C1+C2 set
  recall@10%    : same with k = 10% of the pair's probes
  APFD          : average percentage of faults detected (1.0 = all faults first)
Cross-validation is GROUPED by pair (and by CNI with --loco) so the model never sees the test change.
Baselines: random, C1 only (flipped flows first), rule-based C1+C2 (the hand-written tags).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.model_selection import GroupKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

NON_FEATURES = {"pair", "cni", "simulated", "converge_s", "mismatch", "manifested", "rule_score"}


def models(seed: int):
    out = {
        "logreg": make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, class_weight="balanced")),
        "random_forest": RandomForestClassifier(300, min_samples_leaf=2, class_weight="balanced_subsample", n_jobs=-1, random_state=seed),
        "grad_boost": HistGradientBoostingClassifier(max_depth=4, learning_rate=0.1, random_state=seed),
        "mlp": make_pipeline(StandardScaler(), MLPClassifier((64, 32), early_stopping=True, max_iter=300, random_state=seed)),
    }
    try:
        from xgboost import XGBClassifier  # optional
        out["xgboost"] = XGBClassifier(n_estimators=300, max_depth=4, learning_rate=0.1, eval_metric="logloss", random_state=seed)
    except Exception:
        pass
    return out


def apfd(order_labels: np.ndarray) -> float:
    n, m = len(order_labels), int(order_labels.sum())
    if m == 0:
        return float("nan")
    pos = np.where(order_labels == 1)[0] + 1
    return 1 - pos.sum() / (n * m) + 1 / (2 * n)


def pair_metrics(y: np.ndarray, score: np.ndarray, budget: int, rng) -> dict:
    noise = rng.random(len(y)) * 1e-9  # random tie-breaking
    order = np.argsort(-(score + noise))
    ys = y[order]
    m = ys.sum()
    k10 = max(1, int(round(0.1 * len(y))))
    first = int(np.argmax(ys)) + 1 if m else len(y)
    return {"recall_budget": ys[:budget].sum() / m, "recall_10pct": ys[:k10].sum() / m,
            "apfd": apfd(ys), "first_fail_rank": first, "budget": budget}


def evaluate_scores(df: pd.DataFrame, scores: np.ndarray, rng) -> dict:
    rows = []
    for pair, idx in df.groupby("pair").indices.items():
        y = df["_y"].values[idx]
        if y.sum() == 0:
            continue
        budget = max(1, int((df["rule_score"].values[idx] > 0).sum()))
        rows.append(pair_metrics(y, scores[idx], budget, rng))
    if not rows:
        return {}
    r = pd.DataFrame(rows).mean(numeric_only=True).to_dict()
    r["pairs_evaluated"] = len(rows)
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/dataset.csv")
    ap.add_argument("--out", default="results")
    ap.add_argument("--target", default="mismatch", choices=["mismatch", "manifested"])
    ap.add_argument("--loco", action="store_true", help="leave-one-CNI-out instead of grouped CV by pair")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    df = pd.read_csv(a.data)
    if df["simulated"].any():
        print("#" * 70 + "\n# WARNING: dataset contains SIMULATED labels. Smoke test only; do NOT report.\n" + "#" * 70)
    df["_y"] = df[a.target]
    pos = int(df["_y"].sum())
    print(f"rows={len(df)} pairs={df['pair'].nunique()} positives={pos} ({pos / len(df):.4%})")
    if pos < 10 or df.loc[df["_y"] == 1, "pair"].nunique() < 3:
        sys.exit("Too few positive labels across too few pairs: there is nothing reliable to learn. "
                 "Report this honestly (real CNIs agreed with the spec) instead of forcing a model.")
    feats = [c for c in df.columns if c not in NON_FEATURES and c != "_y"]
    if a.loco:
        feats = [c for c in feats if not c.startswith("cni_")]
        groups = df["cni"].values
        splits = [(np.where(groups != g)[0], np.where(groups == g)[0]) for g in sorted(set(groups))]
    else:
        gkf = GroupKFold(n_splits=min(a.folds, df["pair"].nunique()))
        splits = list(gkf.split(df, df["_y"], df["pair"]))
    rng = np.random.default_rng(a.seed)
    X, y = df[feats].values.astype(float), df["_y"].values
    results = {}
    results["random"] = evaluate_scores(df, rng.random(len(df)), rng)
    results["C1 only (flipped first)"] = evaluate_scores(df, df["flipped"].values.astype(float), rng)
    results["rule-based C1+C2"] = evaluate_scores(df, df["rule_score"].values.astype(float), rng)
    ap_scores = {}
    for name, mdl in models(a.seed).items():
        oof = np.zeros(len(df))
        for tr, te in splits:
            if y[tr].sum() == 0:
                continue
            mdl.fit(X[tr], y[tr])
            oof[te] = mdl.predict_proba(X[te])[:, 1]
        results[name] = evaluate_scores(df, oof, rng)
        results[name]["pr_auc"] = float(average_precision_score(y, oof))
        ap_scores[name] = oof
    os.makedirs(a.out, exist_ok=True)
    tag = f"{a.target}{'_loco' if a.loco else ''}"
    with open(os.path.join(a.out, f"ml_{tag}.json"), "w") as f:
        json.dump(results, f, indent=1)
    cols = ["recall_budget", "recall_10pct", "apfd", "first_fail_rank", "pr_auc", "pairs_evaluated"]
    lines = ["| method | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
    for k, v in results.items():
        lines.append(f"| {k} | " + " | ".join(f"{v.get(c, float('nan')):.3f}" if c != "pairs_evaluated" else str(v.get(c, "")) for c in cols) + " |")
    md = "\n".join(lines)
    with open(os.path.join(a.out, f"ml_{tag}.md"), "w") as f:
        f.write(f"# Ranking results ({'leave-one-CNI-out' if a.loco else 'grouped CV by pair'}, target={a.target})\n\n{md}\n")
    print(md)


if __name__ == "__main__":
    main()
