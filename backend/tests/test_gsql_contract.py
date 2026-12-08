"""Offline contract test: graph/*.gsql must agree with the CSV fixtures.

This does NOT run TigerGraph. It statically checks that every column a LOAD
statement reads exists in its CSV, that value counts match the schema's
attribute counts, and that every query is installed. A live check lives in
scripts/validate_tigergraph.sh.
"""
import csv
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GRAPH = os.path.join(ROOT, "graph")
RAW = os.path.join(ROOT, "data", "raw")

# loading-job filename variable -> CSV
FILE_VARS = {
    "f_customers": "customers.csv", "f_accounts": "accounts.csv",
    "f_transactions": "transactions.csv", "f_cards": "cards.csv",
    "f_devices": "devices.csv", "f_ips": "ips.csv", "f_merchants": "merchants.csv",
    "f_owns": "customer_owns_account.csv", "f_made": "account_made_transaction.csv",
    "f_uses_card": "account_uses_card.csv", "f_uses_device": "account_uses_device.csv",
    "f_connected_from": "account_connected_from_ip.csv",
    "f_paid_to": "transaction_paid_to_merchant.csv",
    "f_received_by": "transaction_received_by_account.csv",
}


def read(name):
    with open(os.path.join(GRAPH, name)) as f:
        return f.read()


def header(csv_name):
    with open(os.path.join(RAW, csv_name), newline="") as f:
        return next(csv.reader(f))


class GsqlContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.load = read("load_data.gsql")
        cls.schema = read("schema.gsql")
        cls.queries = read("queries.gsql")
        cls.statements = re.findall(
            r"LOAD\s+(\w+)\s+TO\s+(VERTEX|EDGE)\s+(\w+)\s+VALUES\s*\((.*?)\)\s*USING",
            cls.load, re.S,
        )

    def test_every_file_variable_is_defined_and_loaded(self):
        defined = set(re.findall(r"DEFINE FILENAME (\w+);", self.load))
        loaded = {s[0] for s in self.statements}
        self.assertEqual(defined, set(FILE_VARS))
        self.assertEqual(loaded, defined)

    def test_load_columns_exist_in_csv_headers(self):
        for var, _kind, target, values in self.statements:
            cols = re.findall(r'\$"([^"]+)"', values)
            hdr = header(FILE_VARS[var])
            for c in cols:
                self.assertIn(c, hdr, f"{target}: column {c!r} missing from {FILE_VARS[var]}")

    def test_load_value_count_matches_schema_attributes(self):
        for var, kind, target, values in self.statements:
            n_values = len(re.findall(r'\$"', values))
            if kind == "VERTEX":
                block = re.search(rf"CREATE VERTEX {target}\s*\((.*?)\)\s*WITH", self.schema, re.S)
                self.assertIsNotNone(block, f"vertex {target} not in schema")
                n_attrs = len([l for l in block.group(1).split(",") if l.strip()])
                self.assertEqual(n_values, n_attrs, f"{target}: {n_values} values vs {n_attrs} attributes")
            else:
                edge = re.search(rf"CREATE DIRECTED EDGE {target}\s*\((.*?)\);", self.schema, re.S)
                self.assertIsNotNone(edge, f"edge {target} not in schema")
                extra = [p for p in edge.group(1).split(",")[2:] if p.strip()]
                self.assertEqual(n_values, 2 + len(extra), f"{target}: value count vs schema")

    def test_csv_ids_in_edges_reference_existing_vertices(self):
        def ids(name):
            with open(os.path.join(RAW, name), newline="") as f:
                return {r["id"] for r in csv.DictReader(f)}
        v = {t: ids(f) for t, f in {
            "Customer": "customers.csv", "Account": "accounts.csv", "Transaction": "transactions.csv",
            "Card": "cards.csv", "Device": "devices.csv", "IP": "ips.csv", "Merchant": "merchants.csv"}.items()}
        spec = {
            "customer_owns_account.csv": ("Customer", "Account"),
            "account_made_transaction.csv": ("Account", "Transaction"),
            "account_uses_card.csv": ("Account", "Card"),
            "account_uses_device.csv": ("Account", "Device"),
            "account_connected_from_ip.csv": ("Account", "IP"),
            "transaction_paid_to_merchant.csv": ("Transaction", "Merchant"),
            "transaction_received_by_account.csv": ("Transaction", "Account"),
        }
        for f, (src, dst) in spec.items():
            with open(os.path.join(RAW, f), newline="") as fh:
                for row in csv.DictReader(fh):
                    cols = list(row.values())
                    self.assertIn(cols[0], v[src], f"{f}: dangling source {cols[0]}")
                    self.assertIn(cols[1], v[dst], f"{f}: dangling target {cols[1]}")

    def test_all_queries_declared_and_installed(self):
        names = re.findall(r"CREATE OR REPLACE QUERY (\w+)", self.queries)
        self.assertEqual(len(names), 6)
        self.assertIn("INSTALL QUERY ALL", self.queries)


if __name__ == "__main__":
    unittest.main()
