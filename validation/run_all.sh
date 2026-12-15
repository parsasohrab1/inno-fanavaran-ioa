#!/usr/bin/env bash
# One-command maturity level 5 reproduction for IOA (CSB public narratives).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

python3 -m pip install -q -r validation/requirements.txt
export PYTHONPATH="$ROOT/validation:${PYTHONPATH:-}"

if [[ ! -f validation/data/processed/csb_investigations.jsonl ]]; then
  echo "Corpus missing — downloading CSB public investigation narratives..."
  python3 -m ioa_eval.download_csb
fi

python3 -m pytest -q validation/tests
python3 -m ioa_eval.run_pipeline "$@"
echo "Done. See results/results.json and figures/."
