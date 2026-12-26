"""Per-probe features, computed from information available BEFORE running any probe."""
from __future__ import annotations

from typing import Dict, List

from netpolrts.analysis import Space
from netpolrts.model import Cluster
from netpolrts.selection import changed_policies, select
from netpolrts.semantics import Evaluator

CNIS = ("calico", "cilium", "antrea")


def _rules(p):
    return len(p.ingress) + len(p.egress) if p else 0


def row_features(old: Cluster, new: Cluster, rows: List[Dict], cni: str) -> List[Dict]:
    sel = select(old, new)
    sp: Space = sel.space
    changes = changed_policies(old, new)
    flip_flows = {p.flow for p in sel.probes if p.reason == "flip"}
    risk_flows = {p.flow for p in sel.probes if p.reason != "flip"}
    eo, en = Evaluator(old), Evaluator(new)
    named, edge_ports, pol_ports = set(), set(), set()
    for _, o, n in changes:
        for pol in (o, n):
            if pol is None:
                continue
            for rule in pol.ingress + pol.egress:
                for ps in rule.ports or ():
                    if isinstance(ps.port, str):
                        named.add(ps.port)
                    elif isinstance(ps.port, int):
                        pol_ports.add(ps.port)
                        if ps.end_port:
                            edge_ports.update({ps.port, ps.end_port, ps.end_port + 1})
                            pol_ports.add(ps.end_port)
    named_nums = {num for c in (old, new) for p in c.pods for nm, num, _ in p.ports if nm in named}
    n_add = sum(1 for _, o, n in changes if o is None)
    n_rem = sum(1 for _, o, n in changes if n is None)
    base = {
        "n_changed": len(changes), "n_added": n_add, "n_removed": n_rem, "n_modified": len(changes) - n_add - n_rem,
        "rules_old": sum(_rules(o) for _, o, _ in changes), "rules_new": sum(_rules(n) for _, _, n in changes),
        "n_pods": sp.n_pods, "n_classes": sel.n_classes, "n_flip_classes": sel.n_flips,
        "scope_frac": len(sel.scope_classes) / max(1, sel.n_classes),
        **{f"tag_{t}": int(t in sel.tags) for t in ("named_port", "endport", "ipblock", "overlap")},
        "n_tags": len(sel.tags),
        **{f"cni_{c}": int(cni == c) for c in CNIS},
    }
    out = []
    for r in rows:
        s, d, port = old.pods[r["s"]], old.pods[r["d"]], r["port"]
        sn, dn = new.pods[r["s"]], new.pods[r["d"]]
        fl = sp.flow_of(s.key, d.key, port, "TCP")
        f = dict(base)
        f.update({
            "spec_old": int(r["spec_old"]), "spec_new": int(r["spec_new"]),
            "flipped": int(r["spec_old"] != r["spec_new"]),
            "in_c1": int(fl in flip_flows), "in_risk": int(fl in risk_flows),
            "rule_score": 2 * int(fl in flip_flows) + int(fl in risk_flows),
            "src_in_scope": int(fl[0] in sel.scope_classes), "dst_in_scope": int(fl[1] in sel.scope_classes),
            "same_ns": int(s.namespace == d.namespace),
            "port_named": int(port in named_nums), "port_edge": int(port in edge_ports),
            "port_in_policy": int(port in pol_ports),
            "dst_iso_in_old": len(eo.selecting(d, "Ingress")),
            "dst_iso_in_new": len(en.selecting(dn, "Ingress")),
            "src_iso_eg_old": len(eo.selecting(s, "Egress")), "src_iso_eg_new": len(en.selecting(sn, "Egress")),
            "src_class_size": len(sp.members[fl[0]]), "dst_class_size": len(sp.members[fl[1]]),
        })
        out.append(f)
    return out
