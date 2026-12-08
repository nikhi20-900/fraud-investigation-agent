#!/usr/bin/env python3
"""Evaluate the fraud detectors on the public PaySim dataset.

PaySim (Lopez-Rojas et al., Kaggle "Synthetic Financial Datasets For Fraud Detection")
is a simulated mobile-money log. It is public and labelled but still *simulated*, and it
has no devices or IPs, so only the transaction-based detectors can fire here:
transaction layering, merchant concentration and transaction velocity. The shared-device,
shared-IP and multi-account-ring detectors are reported as not applicable.

Usage:
    python scripts/evaluate_paysim.py PS_20174392719_1491204439457_log.csv \
        --max-rows 100000 --benign-sample 1000 --out data/paysim_evaluation.json

Method (account level):
  * An account is labelled fraudulent if it is the origin or destination of any row with isFraud=1.
  * Every fraud-labelled account is analysed, plus a random sample of benign accounts.
  * Reported: recall (TPR) over all fraud accounts, FPR over the benign sample, and the
    precision implied at the dataset's natural prevalence (the benign sample is only used to
    estimate FPR, so raw precision on the sample would be misleading).
The first --max-rows rows are used because the in-memory simulator scans all edges per
account; the full 6.3M-row file is too large for it.
"""
import argparse
import csv
import json
import os
import random
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Set, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))

BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)  # PaySim 'step' = 1 hour
SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
APPLICABLE = ["TRANSACTION_LAYERING", "MERCHANT_CONCENTRATION", "TRANSACTION_VELOCITY"]


def acc_id(name: str) -> str:
    # Detectors identify entity kinds by ID prefix ("ACC-", "MERCH-").
    return f"ACC-{name}"


def load_paysim(path: str, max_rows: int) -> Tuple[Dict[str, Any], Set[str], Dict[str, int]]:
    """Convert PaySim rows to the project's graph JSON format. Returns (graph, fraud_accounts, stats)."""
    accounts: Dict[str, Dict[str, Any]] = {}
    merchants: Dict[str, Dict[str, Any]] = {}
    txns: List[Dict[str, Any]] = []
    made, paid_to, received_by = [], [], []
    fraud_accounts: Set[str] = set()
    n_fraud_rows = 0

    def ensure_account(name: str):
        aid = acc_id(name)
        if aid not in accounts:
            accounts[aid] = {"id": aid, "account_number": name, "account_type": "MOBILE_MONEY",
                             "balance": 0.0, "status": "ACTIVE", "opened_date": BASE_TIME.isoformat().replace("+00:00", "Z")}
        return aid

    with open(path, newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            if i >= max_rows:
                break
            tid = f"TXN-{i}"
            ts = (BASE_TIME + timedelta(hours=int(row["step"]))).isoformat().replace("+00:00", "Z")
            txns.append({"id": tid, "amount": float(row["amount"]), "currency": "USD", "timestamp": ts,
                         "status": "COMPLETED", "channel": row["type"]})
            orig = ensure_account(row["nameOrig"])
            made.append({"from_account": orig, "to_transaction": tid})
            dest_name = row["nameDest"]
            if dest_name.startswith("M"):
                mid = f"MERCH-{dest_name}"
                merchants.setdefault(mid, {"id": mid, "name": dest_name, "merchant_category_code": "0000", "risk_level": "LOW"})
                paid_to.append({"from_transaction": tid, "to_merchant": mid})
                dest = None
            else:
                dest = ensure_account(dest_name)
                received_by.append({"from_transaction": tid, "to_account": dest})
            if row["isFraud"] == "1":
                n_fraud_rows += 1
                fraud_accounts.add(orig)
                if dest:
                    fraud_accounts.add(dest)

    graph = {
        "metadata": {"generator": "evaluate_paysim.py", "source": os.path.basename(path)},
        "scenarios": [],
        "vertices": {"Customer": [], "Account": list(accounts.values()), "Transaction": txns,
                     "Card": [], "Device": [], "IP": [], "Merchant": list(merchants.values())},
        "edges": {"OWNS": [], "MADE": made, "USES_CARD": [], "USES_DEVICE": [], "CONNECTED_FROM": [],
                  "PAID_TO": paid_to, "RECEIVED_BY": received_by},
    }
    stats = {"rows": len(txns), "accounts": len(accounts), "fraud_rows": n_fraud_rows,
             "fraud_accounts": len(fraud_accounts)}
    return graph, fraud_accounts, stats


def evaluate(graph: Dict[str, Any], fraud_accounts: Set[str], benign_sample: int, seed: int) -> Dict[str, Any]:
    from app.services.graph_service import GraphService
    from app.services.fraud_detection.pattern_detector import PatternDetector

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
        json.dump(graph, tmp)
        tmp_path = tmp.name
    try:
        detector = PatternDetector(GraphService(data_path=tmp_path))
        rng = random.Random(seed)
        all_accounts = sorted(a["id"] for a in graph["vertices"]["Account"])
        benign = [a for a in all_accounts if a not in fraud_accounts]
        benign_pick = rng.sample(benign, min(benign_sample, len(benign)))
        fraud_pick = sorted(fraud_accounts)

        def run(accounts: List[str]) -> Dict[str, Dict[str, Any]]:
            out = {}
            for a in accounts:
                res = detector.analyze_account(a)
                detected = {f.pattern.value: f.severity.value for f in res.findings}
                out[a] = {"detected": detected,
                          "max_rank": max((SEVERITY_RANK[s] for s in detected.values()), default=0)}
            return out

        fraud_res, benign_res = run(fraud_pick), run(benign_pick)
    finally:
        os.unlink(tmp_path)

    n_f, n_b = len(fraud_pick), len(benign_pick)
    prevalence = n_f / max(len(all_accounts), 1)

    def rates(min_rank: int) -> Dict[str, float]:
        tp = sum(1 for r in fraud_res.values() if r["max_rank"] >= min_rank)
        fp = sum(1 for r in benign_res.values() if r["max_rank"] >= min_rank)
        tpr = tp / n_f if n_f else 0.0
        fpr = fp / n_b if n_b else 0.0
        denom = tpr * prevalence + fpr * (1 - prevalence)
        return {"fraud_flagged": tp, "benign_flagged": fp, "recall": round(tpr, 4), "fpr": round(fpr, 4),
                "implied_precision_at_prevalence": round(tpr * prevalence / denom, 4) if denom else None}

    per_pattern = {}
    for p in APPLICABLE:
        tp = sum(1 for r in fraud_res.values() if p in r["detected"])
        fp = sum(1 for r in benign_res.values() if p in r["detected"])
        per_pattern[p] = {"fraud_flagged": tp, "benign_flagged": fp,
                          "recall": round(tp / n_f, 4) if n_f else 0.0, "fpr": round(fp / n_b, 4) if n_b else 0.0}
    return {
        "fraud_accounts_analyzed": n_f, "benign_accounts_analyzed": n_b,
        "natural_prevalence": round(prevalence, 6),
        "any_finding": rates(1), "medium_or_higher": rates(2), "high_or_higher": rates(3),
        "per_pattern": per_pattern,
        "not_applicable": ["SHARED_DEVICE_RING", "SHARED_IP_CLUSTER", "MULTI_ACCOUNT_RING"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv_path")
    ap.add_argument("--max-rows", type=int, default=100_000)
    ap.add_argument("--benign-sample", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="data/paysim_evaluation.json")
    a = ap.parse_args()

    graph, fraud_accounts, stats = load_paysim(a.csv_path, a.max_rows)
    print(f"Loaded {stats}")
    if not fraud_accounts:
        print("No fraud rows in the first --max-rows rows; increase --max-rows.")
        return 1
    result = {"dataset": stats, "settings": {"max_rows": a.max_rows, "benign_sample": a.benign_sample, "seed": a.seed},
              "results": evaluate(graph, fraud_accounts, a.benign_sample, a.seed)}
    out = a.out if os.path.isabs(a.out) else os.path.join(ROOT, a.out)
    with open(out, "w") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result["results"], indent=2))
    print(f"Report written to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
