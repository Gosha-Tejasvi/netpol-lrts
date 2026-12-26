"""Mine REAL NetworkPolicy changes from public GitHub repositories (commit history).

  GITHUB_TOKEN=... python -m lrts.mine --out data/pairs --max-files 200

Code search needs an authenticated token (10 search requests/min). A personal access token gives 5,000
core requests/hour; the Actions GITHUB_TOKEN only ~1,000/hour, so keep --max-files small there.
Each kept pair records repo, path, commit SHAs, repo license and stars, so the dataset can be cited and
filtered by license. Helm templates (containing '{{') and unparsable files are skipped.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional

import yaml

from netpolrts.loader import load_docs

from .pairs import write_pair

API = "https://api.github.com"
QUERIES = [
    'apiVersion networking.k8s.io/v1 kind NetworkPolicy podSelector extension:yaml',
    'apiVersion networking.k8s.io/v1 kind NetworkPolicy podSelector extension:yml',
    'kind NetworkPolicy namespaceSelector extension:yaml',
    'kind NetworkPolicy ipBlock extension:yaml',
    'kind NetworkPolicy endPort extension:yaml',
    'kind NetworkPolicy egress ports extension:yaml',
    'kind NetworkPolicy matchExpressions extension:yaml',
]


class Gh:
    def __init__(self, token: str):
        self.token = token
        self.last_search = 0.0

    def get(self, url: str, params: Optional[Dict] = None, raw: bool = False, search: bool = False):
        if params:
            url += "?" + urllib.parse.urlencode(params)
        if search:
            wait = 7 - (time.time() - self.last_search)
            if wait > 0:
                time.sleep(wait)
            self.last_search = time.time()
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {self.token}", "User-Agent": "netpol-lrts-miner",
            "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    left = r.headers.get("X-RateLimit-Remaining")
                    if left is not None and int(left) < 3:
                        reset = int(r.headers.get("X-RateLimit-Reset", time.time() + 60))
                        time.sleep(max(1, reset - time.time()) + 2)
                    body = r.read()
                    return body.decode() if raw else json.loads(body)
            except urllib.error.HTTPError as e:
                if e.code in (403, 429):
                    ra = e.headers.get("Retry-After")
                    reset = e.headers.get("X-RateLimit-Reset")
                    time.sleep(int(ra) + 1 if ra else (max(1, int(reset) - time.time()) + 2 if reset else 60))
                    continue
                if e.code in (404, 409, 422, 451):
                    return None
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(5)
        return None


def netpol_docs(text: Optional[str]) -> Optional[List[Dict]]:
    if not text or "{{" in text:
        return None
    try:
        docs = [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
    except yaml.YAMLError:
        return None
    docs = [d for d in docs if d.get("kind") == "NetworkPolicy" and "spec" in d and d.get("metadata", {}).get("name")]
    if not docs:
        return None
    try:
        load_docs(docs)
    except Exception:
        return None
    return docs


def valid_pair(old: List[Dict], new: List[Dict]) -> bool:
    try:
        co, cn = load_docs(old), load_docs(new)
    except Exception:
        return False
    return bool(co.policies) and bool(cn.policies) and set(co.policies) != set(cn.policies)


def search_files(gh: Gh, max_files: int) -> List[Dict]:
    seen, out = set(), []
    for q in QUERIES:
        for page in range(1, 11):
            res = gh.get(f"{API}/search/code", {"q": q, "per_page": 100, "page": page}, search=True)
            if not res or not res.get("items"):
                break
            for it in res["items"]:
                key = (it["repository"]["full_name"], it["path"])
                if key not in seen:
                    seen.add(key)
                    out.append({"repo": key[0], "path": key[1]})
            if len(out) >= max_files:
                return out[:max_files]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/pairs")
    ap.add_argument("--max-files", type=int, default=200)
    ap.add_argument("--max-commits", type=int, default=15)
    ap.add_argument("--max-pairs", type=int, default=400)
    a = ap.parse_args()
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.exit("set GITHUB_TOKEN")
    gh = Gh(token)
    files = search_files(gh, a.max_files)
    print(f"{len(files)} candidate files", flush=True)
    repo_info: Dict[str, Dict] = {}
    n = 0
    for f in files:
        if n >= a.max_pairs:
            break
        repo, path = f["repo"], f["path"]
        if repo not in repo_info:
            ri = gh.get(f"{API}/repos/{repo}") or {}
            repo_info[repo] = {"license": (ri.get("license") or {}).get("spdx_id"), "stars": ri.get("stargazers_count"),
                               "archived": ri.get("archived"), "fork": ri.get("fork")}
        if repo_info[repo].get("fork"):
            continue
        commits = gh.get(f"{API}/repos/{repo}/commits", {"path": path, "per_page": a.max_commits}) or []
        shas = [c["sha"] for c in commits]  # newest first
        cache: Dict[str, Optional[List[Dict]]] = {}

        def docs_at(sha):
            if sha not in cache:
                cache[sha] = netpol_docs(gh.get(f"{API}/repos/{repo}/contents/{urllib.parse.quote(path)}", {"ref": sha}, raw=True))
            return cache[sha]

        for newer, older in zip(shas, shas[1:]):
            old, new = docs_at(older), docs_at(newer)
            if old and new and valid_pair(old, new):
                pid = hashlib.sha1(f"{repo}{path}{older}{newer}".encode()).hexdigest()[:10]
                meta = {"source": "github", "repo": repo, "path": path, "old_sha": older, "new_sha": newer, **repo_info[repo]}
                write_pair(a.out, "gh-" + pid, old, new, meta)
                n += 1
                print(f"  kept {repo}/{path} {older[:7]}..{newer[:7]}", flush=True)
    print(f"done: {n} real change pairs written to {a.out}")


if __name__ == "__main__":
    main()
