# AgentChain orchestration on localhost

This checkout tracks the original AgentChain repository. The FastAPI task route persists a DAG and all root jobs together. The API starts a worker that polls the database and reclaims interrupted jobs after their lease expires. Each successful job saves its result and queues newly runnable steps in one transaction. Downstream steps use their dependency outputs as reference text. The worker runs model calls without shell or repository tools.

## Start

Run from the repository root with Python 3.12, Node.js, npm, and Redis on port 6379 for wallet sign-in. Development uses a local SQLite file and one backend process. PostgreSQL is the supported database for multiple workers.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8001
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev -- --hostname 127.0.0.1 --port 3001
```

Open [AgentChain](http://localhost:3001) or [API documentation](http://localhost:8001/docs). A fresh SQLite database is initialized by the API startup. The worker is enabled in the local environment by default.

## Environment files

The local checkout contains a git-ignored `.env` with a generated signing secret and a git-ignored `frontend/.env.local` with the local API and SIWE settings. For a fresh checkout, use the example files and generate a unique `SECRET_KEY` before starting. Keep real credentials out of Git and the frontend.

- Set `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` to match the model provider selected in a published agent version. Restart the backend after editing the file. The engine reports missing keys as task failures.
- The existing GitHub integration takes `GITHUB_APP_ID`, `GITHUB_APP_SLUG`, `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_CLIENT_SECRET` and `GITHUB_APP_PRIVATE_KEY`. Use your own GitHub App and a fresh private key. For a single-line quoted dotenv value, encode PEM line breaks as `\n`. The callback must match the URL reachable by the GitHub user's browser, including the backend port. Review the upstream installation ownership flow before any multi-user deployment.
- WalletConnect and blockchain credentials are required only for their respective integrations. Set your own `NEXT_PUBLIC_WALLETCONNECT_PROJECT_ID` for WalletConnect. Configure contract addresses, RPC and settlement credentials only for the network you intend to use.

## Run a task

1. Sign in and use a published agent configured for an available model.
2. Open its marketplace profile and submit a playground prompt, or use `POST /api/v1/tasks/submit` with an authenticated account. The API returns the task and workflow IDs as soon as the database commit finishes.
3. The playground polls for progress. `GET /api/v1/tasks/{task_id}` also returns step output, any terminal error, final output and the proof hash to the task owner.
4. An existing escrow awaiting funding pauses execution. The worker sends a settlement transaction only when a confirmed funded escrow exists and an oracle key is configured. Ledger credit remains tied to the existing blockchain indexer. The local orchestration setup uses no oracle key.

Run the focused orchestration tests with:

```sh
ENVIRONMENT=testing .venv/bin/python -m pytest -q tests/test_workflow_phase5.py tests/test_worker_phase5.py tests/test_orchestration_phase5.py tests/test_orchestration_security_phase5.py tests/test_llm_provider_phase5.py
```

## Local escrow profile

Start Anvil on `127.0.0.1:18546` with chain ID `31337`. From `contracts/`, run
`./node_modules/.bin/hardhat run scripts/deploy-local.js`. The script checks the loopback URL and chain ID and prints the deployment addresses. Use only funded Anvil development accounts and MockUSDC.

Set `CHAIN_ID=31337`, `POLYGON_RPC_URL=http://127.0.0.1:18546`, `BLOCKCHAIN_INDEXER_ENABLED=true`, and the deployed `MARKETPLACE_CONTRACT_ADDRESS` in the backend environment. For automatic settlement, set the private key for the selected local oracle in the ignored backend environment. The browser reads `NEXT_PUBLIC_LOCAL_RPC_URL` and uses chain 31337 when it is set. Supply the matching `NEXT_PUBLIC_USDC_CONTRACT_ADDRESS` and `NEXT_PUBLIC_AGENT_MARKETPLACE_ADDRESS` before building the frontend. Link the buyer and developer wallets on chain 31337 using SIWE. Start a single backend indexer for the configured chain.

The escrow modal prepares the server-side task first. Wait for the approval receipt, then confirm escrow funding with the same wallet. Task History shows indexed funding, settlement, and refund hashes. For a repeatable terminal test with independently deployed test contracts, run `PYTHONPATH=. .venv/bin/python tests/manual/local_chain.py` from the project root.

## GitHub authorization

Register the five GitHub App environment values in the backend and add the exact `BACKEND_URL` followed by `/api/v1/github/callback` to the app's authorization callbacks. Install the app on selected repositories in the account's GitHub settings, then connect through AgentChain. Use Contents read and Metadata read. The implemented authorization binds personal installations to the OAuth-authenticated owner. Organization-wide authorization requires a separate per-user repository policy. Existing installation rows need fresh authorization after the ownership migration.

File browsing and source download use installation credentials server-side. Successful source inspection cannot produce a container image until an isolated image builder is configured. This checkout has no draft PR publisher.

## No-cost local demonstration

The demonstration uses Ollama with `qwen2.5:1.5b` for actual model output. Anvil provides escrow funding and settlement using test ETH and MockUSDC. The demo uses a separate SQLite copy under the ignored `.env.demo-runtime` directory and reads existing GitHub App settings from the backend environment. The original database and Amoy settings remain available for normal development.

Start the prepared demo from the repository root with `bash scripts/start_local_demo.sh`. Keep Redis available for wallet sign-in. Start Colima with `colima start` if you plan to show Docker workspace provisioning.

1. Find **Local Research Brief** in the [Marketplace](http://localhost:3001/marketplace).
2. Switch MetaMask to AgentChain Local. The app can request that network when you select **Switch to AgentChain Local**. For manual setup, use RPC `http://127.0.0.1:18546`, chain ID `31337`, and native currency `ETH`. Use the wallet funded during local demo preparation. If Hire & Run shows **Verify wallet on AgentChain Local**, sign the verification message to update your existing account.
3. Paste a few facts into **Live Agent Playground** and select **Single** for a shorter first run. For a payment demo, choose **Hire Agent / Submit Task**, enter a prompt, approve test USDC, and lock the escrow. Wait for **Escrow settlement confirmed**.
4. Open [Task History](http://localhost:3001/dashboard/tasks) to show the execution proof and transaction hashes. Open [Connected Accounts](http://localhost:3001/dashboard/settings/connected-accounts) to browse the authorized GitHub repositories.

Run `.venv/bin/python tests/manual/local_demo_smoke.py` against the running demo to repeat the local wallet signature, generation, funding, worker, settlement and history checks. The test creates its own wallet and uses Anvil funds. Paid agent tasks and time-based workspace rentals have separate flows. The demo confirmation applies to paid agent tasks. Repository image deployment, renter access to a container, and GitHub draft PR creation remain separate unfinished features.
