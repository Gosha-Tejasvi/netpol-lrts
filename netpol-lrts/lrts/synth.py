"""Build a small, runnable cluster around a pair of NetworkPolicy sets.

Real policy files come without pods. To label them on a live cluster we synthesize pods whose
labels/ports make the policies' selectors and ports meaningful. LIMITS (state them in the paper):
at most 2 policy namespaces are kept (others dropped), pods are agnhost containers, only TCP is probed,
ipBlock rules matter only if their CIDR covers the CNI's pod subnet.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from netpolrts.loader import load_docs
from netpolrts.model import Cluster, Pod, Selector, labels

SYSTEM_NS = {"kube-system", "kube-public", "kube-node-lease"}
IMAGE = "registry.k8s.io/e2e-test-images/agnhost:2.43"  # change here if the tag is unavailable
CONTROL_PORT = 9999
META = "kubernetes.io/metadata.name"


def selector_labels(sel: Selector) -> Dict[str, str]:
    d = dict(sel.match_labels)
    for k, op, vals in sel.match_expressions:
        if op == "In" and vals:
            d.setdefault(k, vals[0])
        elif op == "Exists":
            d.setdefault(k, "x")
    return d


def _walk_selectors(pol):
    yield "pod", pol.pod_selector, True
    for rule in pol.ingress + pol.egress:
        for peer in rule.peers or ():
            if peer.pod_selector is not None:
                yield "pod", peer.pod_selector, False
            if peer.ns_selector is not None:
                yield "ns", peer.ns_selector, False


@dataclass
class Synth:
    namespaces: Dict[str, Dict[str, str]]
    pods: List[Dict]                 # {ns,name,labels,ports:[(name,num)]}
    ports: List[int]                 # listening ports (probe these)
    old_docs: List[Dict]
    new_docs: List[Dict]
    dropped: List[str] = field(default_factory=list)

    def cluster(self, which: str, ips: Optional[Dict[Tuple[str, str], str]] = None) -> Cluster:
        docs = self.old_docs if which == "old" else self.new_docs
        c = load_docs(docs)  # policies only
        c.namespaces = {ns: labels(l) for ns, l in self.namespaces.items()}
        c.pods = []
        for i, p in enumerate(self.pods):
            ip = (ips or {}).get((p["ns"], p["name"])) or f"192.168.{i // 250}.{i % 250 + 1}"
            c.pods.append(Pod(p["ns"], p["name"], labels(p["labels"]), ip,
                              tuple((n, num, "TCP") for n, num in p["ports"])))
        return c

    def manifests(self) -> List[Dict]:
        out: List[Dict] = []
        for ns, lab in self.namespaces.items():
            out.append({"apiVersion": "v1", "kind": "Namespace",
                        "metadata": {"name": ns, "labels": {**lab, "lrts": "1"}}})
        for p in self.pods:
            containers = []
            for k, (n, num) in enumerate(p["ports"]):
                port = {"containerPort": num, "protocol": "TCP"}
                if n:
                    port["name"] = n
                containers.append({"name": f"c{k}", "image": IMAGE,
                                   "args": ["netexec", f"--http-port={num}", "--udp-port=-1"], "ports": [port]})
            out.append({"apiVersion": "v1", "kind": "Pod",
                        "metadata": {"name": p["name"], "namespace": p["ns"], "labels": {**p["labels"], "lrts": "1"}},
                        "spec": {"containers": containers, "terminationGracePeriodSeconds": 0}})
        return out


def _policies_of(docs):
    return [d for d in docs if d and d.get("kind") == "NetworkPolicy"]


def build(old_docs: List[Dict], new_docs: List[Dict], max_pods: int = 10, max_ports: int = 3) -> Synth:
    old_docs, new_docs = _policies_of(old_docs), _policies_of(new_docs)
    order: List[str] = []
    for d in old_docs + new_docs:
        ns = d["metadata"].get("namespace", "default")
        if ns not in order:
            order.append(ns)
    kept = order[:2]
    dropped = [f"namespace {n} dropped" for n in order[2:]]
    names = ["synth-a", "synth-b"]
    nsmap = {ns: names[i] for i, ns in enumerate(kept)}

    def remap(docs):
        res = []
        for d in docs:
            ns = d["metadata"].get("namespace", "default")
            if ns not in nsmap:
                continue
            d = copy.deepcopy(d)
            d["metadata"]["namespace"] = nsmap[ns]
            d["metadata"].setdefault("labels", {})["lrts"] = "1"
            spec = d.get("spec", {})
            for rules, key in ((spec.get("ingress") or [], "from"), (spec.get("egress") or [], "to")):
                for r in rules:
                    for peer in r.get(key) or []:
                        ml = (peer.get("namespaceSelector") or {}).get("matchLabels") or {}
                        if META in ml and ml[META] in nsmap:
                            ml[META] = nsmap[ml[META]]
            res.append(d)
        return res

    ro, rn = remap(old_docs), remap(new_docs)
    co, cn = load_docs(ro), load_docs(rn)

    # pod label sets: policy targets first, then peers, then union, then a decoy
    sets: List[Dict[str, str]] = []
    nsl: Dict[str, str] = {}
    ports_num: List[int] = []
    named: Dict[str, int] = {}
    for c in (cn, co):
        for pol in c.policies:
            for kind, sel, _ in _walk_selectors(pol):
                if kind == "pod":
                    ls = selector_labels(sel)
                    if ls and ls not in sets:
                        sets.append(ls)
                else:
                    for k, v in selector_labels(sel).items():
                        if k != META:
                            nsl.setdefault(k, v)
            for rule in pol.ingress + pol.egress:
                for ps in rule.ports or ():
                    if isinstance(ps.port, int):
                        for x in (ps.port, ps.end_port):
                            if x and x not in ports_num and 1 <= x <= 65535:
                                ports_num.append(x)
                    elif isinstance(ps.port, str) and ps.port not in named:
                        named[ps.port] = 18080 + len(named)
    if len(sets) >= 2:
        union = {}
        for s in sets[:2]:
            union.update(s)
        if union not in sets:
            sets.append(union)
    sets.append({"role": "decoy"})
    ns_all = list(nsmap.values()) or ["synth-a"]
    peer_ns = "synth-peer"
    n_ns = len(ns_all) + 1
    per_ns = max(2, min(4, max_pods // n_ns))
    sets = sets[:per_ns]

    listen: List[Tuple[str, int]] = [("", p) for p in ports_num[:max_ports]]
    for n, num in named.items():
        if len(listen) < max_ports and all(num != q for _, q in listen):
            listen.append((n, num))
    if not listen:
        listen = [("", 8080)]
    # named ports must be declared on every pod, even beyond the cap, so policies using them resolve
    for n, num in named.items():
        if all(num != q for _, q in listen):
            listen.append((n, num))
    listen.append(("", CONTROL_PORT))

    namespaces = {ns: {} for ns in ns_all}
    namespaces[peer_ns] = dict(nsl)
    pods = []
    for ns in ns_all + [peer_ns]:
        for i, ls in enumerate(sets):
            pods.append({"ns": ns, "name": f"p{i}", "labels": dict(ls), "ports": [list(x) for x in listen]})
    return Synth(namespaces, pods, sorted({q for _, q in listen}), ro, rn, dropped)
