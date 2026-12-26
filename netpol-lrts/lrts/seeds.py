"""Hand-written seed pairs (recipe-style policies) so the pipeline runs before mining finishes.
These are SEEDS for smoke tests / demos, not research data. Run: python -m lrts.seeds"""
from __future__ import annotations

from .pairs import write_pair

NS = "shop"


def pol(name, target, ingress=None, egress=None, types=None, ns=NS):
    spec = {"podSelector": {"matchLabels": target} if target else {}}
    if ingress is not None:
        spec["ingress"] = ingress
    if egress is not None:
        spec["egress"] = egress
    spec["policyTypes"] = types or (["Ingress"] if ingress is not None else ["Egress"])
    return {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": {"name": name, "namespace": ns}, "spec": spec}


def frm(app=None, nsl=None, ip=None, ports=None):
    peer = {}
    if app:
        peer["podSelector"] = {"matchLabels": {"app": app}}
    if nsl:
        peer["namespaceSelector"] = {"matchLabels": nsl}
    if ip:
        peer["ipBlock"] = ip
    r = {"from": [peer]}
    if ports:
        r["ports"] = ports
    return r


def tcp(port, end=None):
    d = {"protocol": "TCP", "port": port}
    if end:
        d["endPort"] = end
    return d


WEB, API, DB = {"app": "web"}, {"app": "api"}, {"app": "db"}
DENY = pol("default-deny", None, ingress=[])
BASE = [DENY, pol("api-from-web", API, [frm("web", ports=[tcp(8080)])])]

PAIRS = {
    "seed-change-port": (BASE, [DENY, pol("api-from-web", API, [frm("web", ports=[tcp(9090)])])]),
    "seed-add-rule": (BASE, [DENY, pol("api-from-web", API, [frm("web", ports=[tcp(8080)]), frm(nsl={"team": "monitoring"}, ports=[tcp(9090)])])]),
    "seed-named-port": ([DENY, pol("api-from-web", API, [frm("web", ports=[tcp("http")])])],
                        [DENY, pol("api-from-web", API, [frm("web", ports=[tcp("http"), tcp("metrics")])])]),
    "seed-endport": ([DENY, pol("api-range", API, [frm("web", ports=[tcp(8000, 8100)])])],
                     [DENY, pol("api-range", API, [frm("web", ports=[tcp(8000, 8200)])])]),
    "seed-ipblock": (BASE, [DENY, pol("api-from-web", API, [frm("web", ports=[tcp(8080)]),
                     frm(ip={"cidr": "192.168.0.0/16", "except": ["192.168.1.0/24"]}, ports=[tcp(8080)])])]),
    "seed-overlap": (BASE, BASE + [pol("zz-api-extra", API, [frm("db", ports=[tcp(8080)])])]),
    "seed-add-default-deny": ([pol("api-from-web", API, [frm("web", ports=[tcp(8080)])])], BASE),
    "seed-remove-policy": (BASE + [pol("db-from-api", DB, [frm("api", ports=[tcp(5432)])])], BASE),
    "seed-egress-add": (BASE, BASE + [pol("web-egress", WEB, egress=[{"to": [{"podSelector": {"matchLabels": {"app": "api"}}}], "ports": [tcp(8080)]}])]),
    "seed-selector-change": (BASE, [DENY, pol("api-from-web", API, [frm("db", ports=[tcp(8080)])])]),
    "seed-ns-selector": ([DENY, pol("api-from-ns", API, [frm(nsl={"env": "prod"}, ports=[tcp(8080)])])],
                         [DENY, pol("api-from-ns", API, [frm(nsl={"env": "dev"}, ports=[tcp(8080)])])]),
    "seed-remove-rule": ([DENY, pol("api-from-web", API, [frm("web", ports=[tcp(8080)]), frm("db", ports=[tcp(8080)])])], BASE),
}


def main(out="data/pairs"):
    for pid, (o, n) in PAIRS.items():
        write_pair(out, pid, o, n, {"source": "seed"})
    print(f"wrote {len(PAIRS)} seed pairs to {out}")


if __name__ == "__main__":
    main()
