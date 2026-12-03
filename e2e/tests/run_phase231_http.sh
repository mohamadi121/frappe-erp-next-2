#!/usr/bin/env bash
set -euo pipefail
if [[ -z "${E2E_BENCH_PATH:-}" ]]; then
  export E2E_BENCH_PATH="$HOME/asoud-routing-test-20261111"
fi
root="$(cd "$(dirname "$0")/../.." && pwd)"
bench="$E2E_BENCH_PATH"
export PYTHONPATH="$root:$bench/apps/hrms:$bench/apps/frappe:$bench/apps/erpnext:$HOME/frappe-bench/apps/frappe:$HOME/frappe-bench/apps/erpnext"
exec "$bench/env/bin/python" "$root/e2e/tests/phase231_http.py"
