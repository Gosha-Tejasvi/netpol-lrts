"""Policy model -> Kubernetes YAML dict (inverse of netpolrts.loader)."""
from __future__ import annotations

from typing import Dict, List

from netpolrts.model import Peer, Policy, Rule, Selector


def selector_doc(s: Selector) -> Dict:
    d: Dict = {}
    if s.match_labels:
        d["matchLabels"] = dict(sorted(s.match_labels))
    if s.match_expressions:
        d["matchExpressions"] = [
            {"key": k, "operator": op, **({"values": list(v)} if v else {})} for k, op, v in s.match_expressions
        ]
    return d


def peer_doc(p: Peer) -> Dict:
    d: Dict = {}
    if p.pod_selector is not None:
        d["podSelector"] = selector_doc(p.pod_selector)
    if p.ns_selector is not None:
        d["namespaceSelector"] = selector_doc(p.ns_selector)
    if p.ip_block is not None:
        d["ipBlock"] = {"cidr": p.ip_block.cidr}
        if p.ip_block.except_:
            d["ipBlock"]["except"] = list(p.ip_block.except_)
    return d


def rule_doc(r: Rule, peer_key: str) -> Dict:
    d: Dict = {}
    if r.peers:
        d[peer_key] = [peer_doc(p) for p in r.peers]
    if r.ports:
        ports: List[Dict] = []
        for ps in r.ports:
            e: Dict = {"protocol": ps.protocol}
            if ps.port is not None:
                e["port"] = ps.port
            if ps.end_port is not None:
                e["endPort"] = ps.end_port
            ports.append(e)
        d["ports"] = ports
    return d


def policy_doc(p: Policy) -> Dict:
    spec: Dict = {"podSelector": selector_doc(p.pod_selector), "policyTypes": sorted(p.policy_types)}
    if p.ingress:
        spec["ingress"] = [rule_doc(r, "from") for r in p.ingress]
    if p.egress:
        spec["egress"] = [rule_doc(r, "to") for r in p.egress]
    return {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
            "metadata": {"name": p.name, "namespace": p.namespace}, "spec": spec}
