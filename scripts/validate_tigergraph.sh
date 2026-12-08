#!/usr/bin/env bash
# Validates graph/*.gsql against a live TigerGraph Community instance.
#
# Steps: start container -> apply schema -> install queries -> run loading job
#        -> compare vertex/edge counts with the CSVs -> run queries and compare
#        shared-device / shared-IP results with the in-memory simulator.
#
# Requires: docker (with compose v2), curl, python3. First run pulls a ~2 GB image.
# Writes a machine-readable report to data/tigergraph_validation.json.
set -euo pipefail

cd "$(dirname "$0")/.."
CONTAINER=fraud-investigation-tigergraph
GRAPH=FraudNetworkGraph
MNT=/home/tigergraph/mydata
REST=http://localhost:9000

tg() { docker exec -u tigergraph "$CONTAINER" bash -lc "$*"; }

echo "=== 1. Starting TigerGraph ==="
docker compose --profile tigergraph up -d tigergraph
echo "Waiting for services (up to ~5 min)..."
tg 'gadmin start all' >/dev/null 2>&1 || true
for i in $(seq 1 60); do
  if curl -fsS "$REST/echo" >/dev/null 2>&1; then break; fi
  sleep 5
  [ "$i" -eq 60 ] && { echo "TigerGraph did not become ready"; exit 1; }
done

echo "=== 2. Applying schema ==="
# schema.gsql begins with DROP GRAPH, which errors on a fresh instance; tolerate that one error.
tg "gsql $MNT/graph/schema.gsql" || echo "(schema step reported errors above; check they are only the initial DROP)"
tg "gsql -g $GRAPH 'LS'" | tee /tmp/tg_ls.txt | head -40
grep -q "Account" /tmp/tg_ls.txt || { echo "FAIL: schema not created"; exit 1; }

echo "=== 3. Creating loading job and installing queries ==="
tg "gsql $MNT/graph/load_data.gsql"
tg "gsql $MNT/graph/queries.gsql"

echo "=== 4. Running loading job ==="
R=$MNT/raw
tg "gsql -g $GRAPH 'RUN LOADING JOB load_fraud_data USING \
f_customers=\"$R/customers.csv\", f_accounts=\"$R/accounts.csv\", f_transactions=\"$R/transactions.csv\", \
f_cards=\"$R/cards.csv\", f_devices=\"$R/devices.csv\", f_ips=\"$R/ips.csv\", f_merchants=\"$R/merchants.csv\", \
f_owns=\"$R/customer_owns_account.csv\", f_made=\"$R/account_made_transaction.csv\", \
f_uses_card=\"$R/account_uses_card.csv\", f_uses_device=\"$R/account_uses_device.csv\", \
f_connected_from=\"$R/account_connected_from_ip.csv\", f_paid_to=\"$R/transaction_paid_to_merchant.csv\", \
f_received_by=\"$R/transaction_received_by_account.csv\"'"

echo "=== 5. Comparing counts and query results with CSVs / simulator ==="
python3 scripts/compare_tigergraph.py --rest "$REST" --graph "$GRAPH" --out data/tigergraph_validation.json
echo "=== TigerGraph validation complete ==="
