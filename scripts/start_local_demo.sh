#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
root=$PWD
runtime="$root/.env.demo-runtime"
log_for() { printf '%s/%s.log' "$runtime" "$1"; }
responds() { curl --silent --fail --max-time 2 "$1" >/dev/null; }

if [[ ! -f "$runtime/backend.env" || ! -f "$runtime/frontend.env" || ! -f "$runtime/anvil-state.json" ]]; then
  printf '%s\n' 'Prepare the local demo database and Anvil deployment first.' >&2
  exit 1
fi

anvil=$(command -v anvil || true)
if [[ -z "$anvil" && -x "$HOME/.foundry/bin/anvil" ]]; then
  anvil="$HOME/.foundry/bin/anvil"
fi
if ! lsof -nP -iTCP:18546 -sTCP:LISTEN >/dev/null 2>&1; then
  if [[ -z "$anvil" ]]; then
    printf '%s\n' 'Foundry Anvil is required.' >&2
    exit 1
  fi
  nohup "$anvil" --host 127.0.0.1 --port 18546 --chain-id 31337 --state "$runtime/anvil-state.json" \
    --state-interval 5 --block-time 2 --silent </dev/null >>"$(log_for anvil)" 2>&1 &
fi

if ! responds 'http://127.0.0.1:11434/api/tags'; then
  export OLLAMA_HOST=127.0.0.1:11434 OLLAMA_MODELS="$runtime/models" OLLAMA_NO_CLOUD=1
  nohup "$runtime/ollama/ollama" serve </dev/null >>"$(log_for ollama)" 2>&1 &
fi

if ! responds 'http://127.0.0.1:8001/health'; then
  (
    set -a
    source "$runtime/backend.env"
    set +a
    nohup "$root/.venv/bin/python" -m uvicorn backend.main:app --host 127.0.0.1 --port 8001 \
      </dev/null >>"$(log_for backend)" 2>&1 &
  )
fi

if ! responds 'http://127.0.0.1:3001/'; then
  (
    cd "$root/frontend"
    set -a
    source "$runtime/frontend.env"
    set +a
    bundled_node="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin"
    if [[ -x "$bundled_node/node" ]]; then
      export PATH="$bundled_node:$PATH"
    fi
    npm run build >>"$(log_for frontend)" 2>&1
    nohup npm run start -- --hostname 127.0.0.1 --port 3001 </dev/null >>"$(log_for frontend)" 2>&1 &
  )
fi

for attempt in {1..30}; do
  if responds 'http://127.0.0.1:8001/health' && responds 'http://127.0.0.1:3001/' &&
     responds 'http://127.0.0.1:11434/api/tags'; then
    printf '%s\n' 'AgentChain demo is running at http://localhost:3001.'
    exit 0
  fi
  sleep 1
done
printf 'The demo did not start. Check logs in %s.\n' "$runtime" >&2
exit 1
