# netpol-lrts — Learning-assisted, change-aware test selection for Kubernetes NetworkPolicy updates

**Idea.** After a NetworkPolicy edit you cannot probe every pod pair (N(N-1)·P probes). We keep an *exact*
selector (C1: pod equivalence classes + semantic diff, one probe per flipped flow class — safe by construction) and
replace the hand-written "CNI-risk" rules (old C2) with a **model learned from real data**: which extra probes are
likely to expose a mismatch between what the NetworkPolicy spec says and what a real CNI (Calico, Cilium, Antrea) does.
Convergence handling (C3) = canary polling instead of fixed sleeps.

```
 real policy history (GitHub) ──mine──▶ data/pairs/<id>/{old,new}.yaml
        │                                   │ synth (pods around the policies)
        │                                   ▼
        │                    Kind + {Calico|Cilium|Antrea} (GitHub Actions)
        │                       label every probe: spec vs observed (before & after)
        ▼                                   ▼
   seed + augmented pairs            data/labels/<cni>/<pair>.json
                                            │ features (computed BEFORE probing)
                                            ▼
                         data/dataset.csv ──train──▶ rank probes by risk ──▶ results/ml_*.md
```

## Status — read this first
| Part | State |
|---|---|
| `netpolrts/` exact core (C1, C2 rules, C3, simulator), 29 tests | done, tested (from v1) |
| `lrts/emit, synth, features, dataset, train, simlabel, augment, seeds` | done, **34 tests pass** |
| `lrts/mine.py` (GitHub history miner) | written, **never run against the live GitHub API** (needs a token) |
| `lrts/labeler.py` + `label.yml` (live labeling on Kind) | written, **never run on a real cluster**. First run = debugging session |
| ML results | **none yet**. Anything produced from `simlabel` is a smoke test and the trainer prints a warning |

## Run order (no Git needed; everything from the GitHub website)
1. Upload this folder to a new repo (see "Uploading" below). Open **Actions → tests → Run workflow**: expect green.
2. **Actions → label-probes-on-real-cni → Run workflow**, `cni=calico`, `max_pairs_per_shard=2`. This labels 2 seed pairs per shard
   as a first live test. Open the logs; expect lines like `seed-change-port: 270 probes, N new-verdict mismatches`.
   Likely first problems: image tag unavailable (edit `IMAGE` in `lrts/synth.py`), `agnhost connect` output format
   (edit `probe_once` in `lrts/labeler.py`), CNI manifest version 404 (bump versions at top of `label.yml`).
3. Once labels appear in `data/labels/calico/`, run it with `max_pairs_per_shard=1000`, then `cilium`, then `antrea`.
4. **Actions → mine-real-policy-changes** (optional secret `MINE_TOKEN`) to add real change pairs; re-run step 3 on the new pairs.
5. Optional: `python -m lrts.augment` adds mutation-based pairs on top of real policy sets (label them "real base + synthetic edit" in the paper).
6. **Actions → train-and-evaluate** (also `loco=true` for leave-one-CNI-out). Results appear in the run summary and `results/`.

Local (laptop) smoke test, no cluster:
```
pip install -r requirements.txt
set PYTHONPATH=.          (Windows cmd)   |   export PYTHONPATH=.   (Linux/Mac)
python -m pytest -q
python -m lrts.simlabel --pairs data/pairs --out out_sim
python -m lrts.dataset --labels out_sim --out out_sim.csv --allow-simulated
python -m lrts.train --data out_sim.csv --out out_sim_results     # prints a SIMULATED warning
```

## What is measured
Per held-out policy change (pairs are never split between train and test): rank all candidate probes by predicted risk;
report **recall@budget** (budget = size of the rule-based C1+C2 set), **recall@10%**, **APFD**, **rank of first failure**, PR-AUC.
Baselines: random, C1-only, rule-based C1+C2. Models: logistic regression, random forest, gradient boosting, MLP (neural);
XGBoost if installed. Targets: `mismatch` (observed ≠ spec after the change) or `manifested` (agreed before, not after).
`--loco` tests generalisation to a CNI never seen in training.

## Honest limitations (keep them in the paper)
- If real CNIs rarely deviate from the spec, there are few positive labels; `train.py` refuses to fit below 10 positives
  over 3 pairs. "Little to learn" is a legitimate, reportable finding.
- Pods are synthesized around mined policies (≤2 policy namespaces, agnhost, TCP only). ipBlock rules only matter when the CIDR covers the pod subnet (192.168.0.0/16 in `live/kind-config.yaml`).
- Mined pairs are real *policy* changes but not real *clusters*. State this.
- Features must be computable before probing (they are); never add observed verdicts as features.
- The neural model here is an MLP. A GNN over the pod–policy graph is future work (not implemented).
- Check each source repo's licence (stored in `meta.json`) before redistributing mined YAML; cite sources.
- Novelty must still be checked against IEEE Xplore / ACM DL / Scopus.

## Uploading to GitHub without Git
Create a new empty repo → **Add file → Upload files** → drag the *contents* of the folder (including `.github`).
If the browser skips the hidden `.github` folder, create each workflow with **Add file → Create new file**, typing the path
`.github/workflows/label.yml` and pasting the file's text. Then Settings → Actions → General → Workflow permissions →
**Read and write permissions** (needed for the bots to commit data).

## Layout
`netpolrts/` exact engine · `lrts/` mining, synthesis, labeling, features, ML · `data/pairs` change pairs ·
`data/labels` live labels · `.github/workflows` mine / label / train / tests · `tests/`
