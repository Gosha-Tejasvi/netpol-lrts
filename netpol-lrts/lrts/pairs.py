"""Read/write policy-change pairs: data/pairs/<id>/{old.yaml,new.yaml,meta.json}."""
from __future__ import annotations

import json
import os
from typing import Dict, Iterator, List, Tuple

import yaml


def load_pair(d: str) -> Tuple[str, List[Dict], List[Dict], Dict]:
    pid = os.path.basename(d.rstrip("/"))
    with open(os.path.join(d, "old.yaml")) as f:
        old = [x for x in yaml.safe_load_all(f) if x]
    with open(os.path.join(d, "new.yaml")) as f:
        new = [x for x in yaml.safe_load_all(f) if x]
    meta = {}
    mp = os.path.join(d, "meta.json")
    if os.path.exists(mp):
        with open(mp) as f:
            meta = json.load(f)
    return pid, old, new, meta


def iter_pairs(root: str) -> Iterator[Tuple[str, List[Dict], List[Dict], Dict]]:
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if os.path.isfile(os.path.join(d, "old.yaml")) and os.path.isfile(os.path.join(d, "new.yaml")):
            yield load_pair(d)


def write_pair(root: str, pid: str, old: List[Dict], new: List[Dict], meta: Dict) -> str:
    d = os.path.join(root, pid)
    os.makedirs(d, exist_ok=True)
    for fn, docs in (("old.yaml", old), ("new.yaml", new)):
        with open(os.path.join(d, fn), "w") as f:
            yaml.safe_dump_all(docs, f, sort_keys=False)
    with open(os.path.join(d, "meta.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return d
