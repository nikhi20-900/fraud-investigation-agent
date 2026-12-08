"""Checks that scripts/evaluate_paysim.py maps PaySim-format rows into a graph the detectors accept.

Uses a tiny hand-made file in PaySim's column format (tests/fixtures/paysim_format_sample.csv).
It is NOT real PaySim data, so these tests verify the adapter, not detection quality.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "paysim_format_sample.csv")

import evaluate_paysim as ep  # noqa: E402


class PaysimAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.fraud, cls.stats = ep.load_paysim(FIXTURE, max_rows=10_000)

    def test_row_and_edge_mapping(self):
        e = self.graph["edges"]
        self.assertEqual(self.stats["rows"], len(self.graph["vertices"]["Transaction"]))
        self.assertEqual(len(e["MADE"]), self.stats["rows"])
        self.assertEqual(len(e["PAID_TO"]) + len(e["RECEIVED_BY"]), self.stats["rows"])
        self.assertTrue(all(a["id"].startswith("ACC-") for a in self.graph["vertices"]["Account"]))
        self.assertTrue(all(m["id"].startswith("MERCH-") for m in self.graph["vertices"]["Merchant"]))

    def test_fraud_labels_include_origin_and_destination(self):
        self.assertIn("ACC-C1111111", self.fraud)
        self.assertIn("ACC-C4444444", self.fraud)
        self.assertNotIn("ACC-C900000", self.fraud)

    def test_max_rows_is_respected(self):
        _, _, stats = ep.load_paysim(FIXTURE, max_rows=5)
        self.assertEqual(stats["rows"], 5)

    def test_detectors_run_end_to_end_and_flag_chain_and_burst(self):
        result = ep.evaluate(self.graph, self.fraud, benign_sample=10, seed=1)
        pp = result["per_pattern"]
        self.assertGreaterEqual(pp["TRANSACTION_LAYERING"]["fraud_flagged"], 1)
        self.assertGreaterEqual(pp["TRANSACTION_VELOCITY"]["fraud_flagged"], 1)
        self.assertEqual(result["benign_accounts_analyzed"], 10)
        self.assertIn("SHARED_DEVICE_RING", result["not_applicable"])


if __name__ == "__main__":
    unittest.main()
