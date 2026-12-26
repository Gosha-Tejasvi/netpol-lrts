import json
import os
import subprocess
import sys

import yaml

from lrts.emit import policy_doc
from lrts.mine import netpol_docs, valid_pair
from lrts.pairs import iter_pairs
from lrts.seeds import PAIRS
from lrts.synth import build
from netpolrts.loader import load_docs
from netpolrts.selection import select
from netpolrts.semantics import Evaluator


def test_emit_roundtrip_all_seed_policies():
    for old, new in PAIRS.values():
        for docs in (old, new):
            c = load_docs(docs)
            again = load_docs([policy_doc(p) for p in c.policies])
            assert set(c.policies) == set(again.policies)


def test_synth_builds_consistent_cluster():
    for pid, (old, new) in PAIRS.items():
        syn = build(old, new)
        assert 4 <= len(syn.pods) <= 20, pid
        co, cn = syn.cluster("old"), syn.cluster("new")
        assert len(co.pods) == len(cn.pods)
        sel = select(co, cn)          # must not raise (pod sets identical)
        assert sel.n_classes >= 1
        kinds = [m["kind"] for m in syn.manifests()]
        assert kinds.count("Pod") == len(syn.pods)


def test_seed_pairs_have_verdict_changes_or_risk():
    flipped = 0
    for pid, (old, new) in PAIRS.items():
        syn = build(old, new)
        s = select(syn.cluster("old"), syn.cluster("new"))
        flipped += bool(s.probes)
    assert flipped >= 10


def test_mine_filters():
    helm = "kind: NetworkPolicy\nmetadata: {name: {{ .Values.n }}}\nspec: {}"
    assert netpol_docs(helm) is None
    ok = "apiVersion: networking.k8s.io/v1\nkind: NetworkPolicy\nmetadata: {name: a, namespace: x}\nspec: {podSelector: {}, policyTypes: [Ingress]}"
    docs = netpol_docs(ok)
    assert docs and not valid_pair(docs, docs)


def test_pipeline_smoke(tmp_path):
    env = dict(os.environ, PYTHONPATH=".")
    run = lambda *a: subprocess.run([sys.executable, "-m", *a], env=env, capture_output=True, text=True, check=True)
    out = str(tmp_path / "sim")
    run("lrts.simlabel", "--pairs", "data/pairs", "--out", out)
    csv = str(tmp_path / "d.csv")
    run("lrts.dataset", "--labels", out, "--out", csv, "--allow-simulated")
    r = run("lrts.train", "--data", csv, "--out", str(tmp_path / "res"))
    assert "random_forest" in r.stdout and "WARNING" in r.stdout
