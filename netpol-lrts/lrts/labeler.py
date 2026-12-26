"""LIVE labeling: run old/new policies on the current kubectl context and record, for every probe,
what the spec says and what the CNI actually did.   >>> NOT TESTED against a real cluster in the
authoring environment; run it first on one pair on Kind and read the debug output. <<<

  python -m lrts.labeler --pairs data/pairs --out out --cni calico --shard 0/4

Per pair it: creates synthetic namespaces+pods, applies OLD policies, probes every ordered pod pair on
every listening port (obs_old), applies NEW policies, polls a canary until it flips (converge_s), probes
everything again (obs_new). Output: out/<cni>/<pair>.json  (see dataset.py for the format).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

import yaml

from netpolrts.semantics import Evaluator

from .pairs import iter_pairs
from .synth import Synth, build

PROBE = "/agnhost connect {ip}:{port} --timeout=1s --protocol=tcp"


def sh(args: List[str], inp: Optional[str] = None, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=inp, capture_output=True, text=True, timeout=timeout)


def kubectl_apply(docs: List[Dict]):
    r = sh(["kubectl", "apply", "-f", "-"], yaml.safe_dump_all(docs))
    if r.returncode:
        raise RuntimeError("kubectl apply failed: " + r.stderr[-500:])


def cleanup(syn: Synth):
    for ns in syn.namespaces:
        sh(["kubectl", "delete", "ns", ns, "--wait=true", "--timeout=120s", "--ignore-not-found"], timeout=200)


def wait_ready(syn: Synth, timeout: int = 240):
    for ns in syn.namespaces:
        r = sh(["kubectl", "wait", "--for=condition=Ready", "pod", "--all", "-n", ns, f"--timeout={timeout}s"], timeout=timeout + 30)
        if r.returncode:
            raise RuntimeError(f"pods not ready in {ns}: {r.stderr[-300:]}")


def pod_ips(syn: Synth) -> Dict[Tuple[str, str], str]:
    ips = {}
    for ns in syn.namespaces:
        r = sh(["kubectl", "get", "pods", "-n", ns, "-o", "json"])
        for it in json.loads(r.stdout)["items"]:
            ips[(ns, it["metadata"]["name"])] = it["status"].get("podIP", "")
    return ips


def probe_once(src_ns: str, src: str, ip: str, port: int) -> Optional[bool]:
    """True=connected, False=timed out (denied), None=infrastructure error (row is dropped)."""
    cmd = ["kubectl", "exec", "-n", src_ns, src, "-c", "c0", "--"] + PROBE.format(ip=ip, port=port).split()
    try:
        r = sh(cmd, timeout=15)
    except subprocess.TimeoutExpired:
        return None
    if r.returncode == 0:
        return True
    out = (r.stdout + r.stderr)
    if "TIMEOUT" in out:
        return False
    return None


def probe_all(syn: Synth, ips: Dict[Tuple[str, str], str], workers: int = 8) -> Dict[Tuple[int, int, int], Optional[bool]]:
    jobs = [(i, j, port) for i in range(len(syn.pods)) for j in range(len(syn.pods)) if i != j for port in syn.ports]

    def run(job):
        i, j, port = job
        s, d = syn.pods[i], syn.pods[j]
        return job, probe_once(s["ns"], s["name"], ips[(d["ns"], d["name"])], port)

    with ThreadPoolExecutor(workers) as ex:
        return dict(ex.map(run, jobs))


def label_pair(pid: str, old_docs, new_docs, cni: str, settle: float, workers: int, debug: bool) -> Optional[Dict]:
    syn = build(old_docs, new_docs)
    if not syn.old_docs or not syn.new_docs:
        return None
    cleanup(syn)
    try:
        kubectl_apply(syn.manifests())
        wait_ready(syn)
        ips = pod_ips(syn)
        co, cn = syn.cluster("old", ips), syn.cluster("new", ips)
        eo, en = Evaluator(co), Evaluator(cn)
        kubectl_apply(syn.old_docs)
        time.sleep(settle)
        obs_old = probe_all(syn, ips, workers)
        # apply new: delete removed policies, apply the rest
        old_names = {(d["metadata"]["namespace"], d["metadata"]["name"]) for d in syn.old_docs}
        new_names = {(d["metadata"]["namespace"], d["metadata"]["name"]) for d in syn.new_docs}
        for ns, n in old_names - new_names:
            sh(["kubectl", "delete", "netpol", n, "-n", ns, "--ignore-not-found"])
        t0 = time.monotonic()
        if syn.new_docs:
            kubectl_apply(syn.new_docs)
        # canary: first flow whose spec verdict flips
        converge = None
        pods = co.pods
        canary = None
        for i, s in enumerate(pods):
            for j, d in enumerate(pods):
                if i == j:
                    continue
                for port in syn.ports:
                    if eo.allowed(s, d, port, "TCP") != en.allowed(cn.pods[i], cn.pods[j], port, "TCP"):
                        canary = (i, j, port)
                        break
                if canary:
                    break
            if canary:
                break
        if canary:
            i, j, port = canary
            want = en.allowed(cn.pods[i], cn.pods[j], port, "TCP")
            while time.monotonic() - t0 < 90:
                got = probe_once(syn.pods[i]["ns"], syn.pods[i]["name"], ips[(syn.pods[j]["ns"], syn.pods[j]["name"])], port)
                if got == want:
                    converge = time.monotonic() - t0
                    break
                time.sleep(0.25)
        time.sleep(settle)
        obs_new = probe_all(syn, ips, workers)
        rows = []
        for (i, j, port), oo in obs_old.items():
            on = obs_new[(i, j, port)]
            if oo is None or on is None:
                continue
            rows.append({"s": i, "d": j, "port": port,
                         "spec_old": eo.allowed(co.pods[i], co.pods[j], port, "TCP"),
                         "spec_new": en.allowed(cn.pods[i], cn.pods[j], port, "TCP"),
                         "obs_old": oo, "obs_new": on})
        if debug:
            bad = sum(r["obs_new"] != r["spec_new"] for r in rows)
            print(f"  {pid}: {len(rows)} probes, {bad} new-verdict mismatches, converge={converge}", flush=True)
        return {"pair": pid, "cni": cni, "simulated": False, "namespaces": syn.namespaces,
                "pods": [{**p, "ip": ips[(p["ns"], p["name"])]} for p in syn.pods],
                "old_docs": syn.old_docs, "new_docs": syn.new_docs, "converge_s": converge,
                "dropped": syn.dropped, "rows": rows}
    finally:
        cleanup(syn)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", default="data/pairs")
    ap.add_argument("--out", default="out")
    ap.add_argument("--cni", required=True)
    ap.add_argument("--shard", default="0/1", help="i/n")
    ap.add_argument("--settle", type=float, default=8.0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--max-pairs", type=int, default=10**9)
    a = ap.parse_args()
    i, n = map(int, a.shard.split("/"))
    outdir = os.path.join(a.out, a.cni)
    os.makedirs(outdir, exist_ok=True)
    done = 0
    for k, (pid, old, new, meta) in enumerate(iter_pairs(a.pairs)):
        if k % n != i or done >= a.max_pairs:
            continue
        target = os.path.join(outdir, pid + ".json")
        if os.path.exists(target):
            continue
        try:
            res = label_pair(pid, old, new, a.cni, a.settle, a.workers, True)
        except Exception as e:  # keep going: one bad pair must not stop the run
            print(f"  {pid}: SKIPPED ({e})", file=sys.stderr, flush=True)
            continue
        if res:
            with open(target, "w") as f:
                json.dump(res, f)
            done += 1


if __name__ == "__main__":
    main()
