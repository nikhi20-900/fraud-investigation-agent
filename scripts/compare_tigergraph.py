#!/usr/bin/env python3
"""Compare a live TigerGraph load with the CSV fixtures and the in-memory simulator.

Called by scripts/validate_tigergraph.sh. Checks:
  1. vertex and edge counts in TigerGraph equal the CSV row counts
  2. find_shared_devices / find_shared_ips return the same groups as the simulator

Exits non-zero on any mismatch and writes a JSON report.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import urllib.request
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))

VERTEX_FILES = {
    "Customer": "customers.csv",
    "Account": "accounts.csv",
    "Transaction": "transactions.csv",
    "Card": "cards.csv",
    "Device": "devices.csv",
    "IP": "ips.csv",
    "Merchant": "merchants.csv",
}
# edge type -> (csv, source vertex, target vertex)
EDGE_FILES = {
    "OWNS": ("customer_owns_account.csv", "Customer", "Account"),
    "MADE": ("account_made_transaction.csv", "Account", "Transaction"),
    "USES_CARD": ("account_uses_card.csv", "Account", "Card"),
    "USES_DEVICE": ("account_uses_device.csv", "Account", "Device"),
    "CONNECTED_FROM": ("account_connected_from_ip.csv", "Account", "IP"),
    "PAID_TO": ("transaction_paid_to_merchant.csv", "Transaction", "Merchant"),
    "RECEIVED_BY": ("transaction_received_by_account.csv", "Transaction", "Account"),
}
CONTAINER = "fraud-investigation-tigergraph"


def csv_rows(name: str) -> int:
    with open(os.path.join(ROOT, "data", "raw", name), newline="") as f:
        return sum(1 for _ in csv.DictReader(f))


def first_int(obj: Any) -> Optional[int]:
    if isinstance(obj, bool):
        return None
    if isinstance(obj, int):
        return obj
    if isinstance(obj, dict):
        for v in obj.values():
            r = first_int(v)
            if r is not None:
                return r
    if isinstance(obj, list):
        for v in obj:
            r = first_int(v)
            if r is not None:
                return r
    return None


def interpret(graph: str, body: str) -> Any:
    """Run an interpreted GSQL query inside the container and parse its JSON output."""
    q = f"INTERPRET QUERY () FOR GRAPH {graph} {{ {body} }}"
    out = subprocess.run(
        ["docker", "exec", "-u", "tigergraph", CONTAINER, "bash", "-lc",
         f"gsql -g {graph} '{q}'"],
        capture_output=True, text=True,
    )
    text = out.stdout
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError(f"No JSON in gsql output:\n{text}\n{out.stderr}")
    return json.loads(m.group(0))


def rest_query(rest: str, graph: str, name: str, **params) -> Any:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    with urllib.request.urlopen(f"{rest}/query/{graph}/{name}?{qs}", timeout=60) as r:
        return json.load(r)


def find_dicts_with_key(obj: Any, key: str) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    if isinstance(obj, dict):
        if key in obj:
            found.append(obj)
        for v in obj.values():
            found.extend(find_dicts_with_key(v, key))
    elif isinstance(obj, list):
        for v in obj:
            found.extend(find_dicts_with_key(v, key))
    return found


def groups(items: List[Dict[str, Any]], id_key: str) -> Set[Tuple[str, Tuple[str, ...]]]:
    return {(i[id_key], tuple(sorted(i["account_ids"]))) for i in items}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rest", default="http://localhost:9000")
    ap.add_argument("--graph", default="FraudNetworkGraph")
    ap.add_argument("--out", default="data/tigergraph_validation.json")
    a = ap.parse_args()

    report: Dict[str, Any] = {"vertex_counts": {}, "edge_counts": {}, "queries": {}, "ok": True}

    for vt, f in VERTEX_FILES.items():
        exp = csv_rows(f)
        got = first_int(interpret(a.graph, f"S = {{{vt}.*}}; PRINT S.size();"))
        report["vertex_counts"][vt] = {"expected": exp, "actual": got, "match": exp == got}

    for et, (f, src, dst) in EDGE_FILES.items():
        exp = csv_rows(f)
        got = first_int(interpret(
            a.graph,
            f"SumAccum<INT> @@n; S = SELECT s FROM {src}:s -({et}:e)- {dst}:t ACCUM @@n += 1; PRINT @@n;",
        ))
        report["edge_counts"][et] = {"expected": exp, "actual": got, "match": exp == got}

    from app.services.graph_service import GraphService
    sim = GraphService()
    for qname, id_key, sim_fn in (
        ("find_shared_devices", "device_id", sim.find_shared_devices),
        ("find_shared_ips", "ip_id", sim.find_shared_ips),
    ):
        tg_items = find_dicts_with_key(rest_query(a.rest, a.graph, qname, min_accounts=2), id_key)
        # GSQL tuples may expose ids under the tuple field name; fall back to that spelling
        tg = groups(tg_items, id_key) if tg_items else set()
        exp = groups(sim_fn(2), id_key)
        report["queries"][qname] = {
            "simulator_groups": len(exp), "tigergraph_groups": len(tg),
            "match": tg == exp, "only_in_tigergraph": sorted(tg - exp), "only_in_simulator": sorted(exp - tg),
        }

    for section in ("vertex_counts", "edge_counts", "queries"):
        for k, v in report[section].items():
            if not v["match"]:
                report["ok"] = False
                print(f"MISMATCH {section}.{k}: {v}")

    out = os.path.join(ROOT, a.out)
    with open(out, "w") as f:
        json.dump(report, f, indent=2)
    print(("PASS" if report["ok"] else "FAIL") + f" - report written to {a.out}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
