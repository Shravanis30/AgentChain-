# AgentChain-Orchestrated browser verification

Run date: 18 November 2026. Testing was interrupted before the final browser pass. This report records observed results only. **12 PASS, 1 FAIL, 5 BLOCKED, 1 NOT IMPLEMENTED, 3 NOT TESTED.**

| Feature | Browser Tested | API Tested | Result | Issues | Fix |
|---|---|---|---|---|---|
| Landing page | Yes | Marketplace and exchange rate 200 | PASS | First run emitted a hydration warning | Recorded for retest |
| Responsive viewport rendering | 1440 × 900, 768 × 1024, 390 × 844 | — | PASS | Document widths matched each viewport. The mobile header separately failed its visual check | See navigation row |
| Mobile navigation | Yes, screenshot | — | FAIL | Wallet and theme controls clipped the menu toggle at 390 px | Moved wallet action into the small-screen menu and placed desktop secondary links under More when signed in. Follow-up browser result was not observed |
| API docs and health | Yes | GET /docs, /openapi.json, /health returned 200 | PASS | — | — |
| Email registration and sign-in | Yes, isolated fixture accounts | Both POSTs returned 200 | PASS | First automation attempt filled the form before hydration | Waited for the enabled form before filling. Removed hard-coded admin credential autofill |
| Dashboard overview and workspace listing | Yes | Owned agents and workspace lists returned 200 | PASS | — | — |
| Marketplace and agent profile | Yes | List and detail returned 200 | PASS | Empty results and 404s could display fabricated agents | Removed synthetic fallback records |
| Agent creation, validation and publication | Creation form navigation initiated. Publishing in wallet not exercised | Create, validate, publish returned 200 in fixture | PASS | This pass covers backend publication only | — |
| Playground task creation and completion | Yes | Submit and detail returned 200 | PASS | Successful provider calls required a test boundary because no live model key was available | Used a labeled deterministic provider in an isolated API process |
| Dependency results, step output and refresh | Yes | Three completed steps and proof matched SQLite | PASS | Task selection and output previously disappeared on refresh | Kept task ID in the URL and loaded persisted step results |
| Worker retry, expired lease, fork/join and cancellation | No | Automated backend tests | PASS | Fork/join readiness was tested in one worker. Concurrent worker execution and process termination were outside the observed run | Added fork/join, transient failure, and expired lease coverage |
| Parallel execution with multiple live workers and restart mid-call | No | No | NOT TESTED | Local SQLite session ran a single worker. A lease-recovery test does not prove concurrent execution | — |
| Workspace Docker lifecycle | List only | Docker lifecycle suite, 4 passed | PASS | Initial in-sandbox run could not reach the Docker socket | Re-ran with scoped local Docker access |
| Profile editing, wallet history and billing | Navigation attempted | No conclusive end-to-end check | NOT TESTED | Browser navigation was interrupted by a runtime/network failure | — |
| Admin screens and actions | No conclusive privileged UI check | Non-admin rejection covered in Python suite | NOT TESTED | Privileged route and action verification incomplete | Removed the hard-coded login page shortcut |
| Wallet extension sign-in and browser settlement | No completed wallet connection | SIWE regression suite and local contract verification | BLOCKED | Browser wallet connection and signing did not complete | — |
| GitHub connection and private repository listing | Connection routes inspected | Fixture coverage only | BLOCKED | Missing live app credentials. The upstream installation binding still needs ownership review | Removed non-test fake repo/token fallback and made missing credentials return 503 |
| GitHub repository selection, file access and repo-backed build | No live path | Fixture coverage only | BLOCKED | Missing authorized installation | — |
| GitHub pull request creation | No | No creation endpoint located in the integration | NOT IMPLEMENTED | — | — |
| Local EVM deployment, funding, settlement, refund and indexer | No browser signature | Anvil RPC and SQLite end-to-end | PASS | Web3 supplied byte-valued hashes without the prefix the indexer expected | Canonicalized hashes, checked chain ID and prevented funding-event replay from overwriting terminal state |
| Production OpenAI or Anthropic workflow | No | No live provider call | BLOCKED | Provider API key required | — |
| Integrated browser escrow and transaction history | No | Contracts and indexer verified independently | BLOCKED | Main UI still uses its configured wallet network, and no browser wallet was connected to the Anvil deployment | — |

## Browser and network evidence

- Chrome 157.0.8103.79, headless via Playwright. The in-app browser rendered the landing page but later produced navigation timeouts and `ERR_NETWORK_IO_SUSPENDED`.
- Initial Chrome console reported `Extra attributes from the server: style` during landing-page hydration. A subsequent route sweep reported `Invalid or unexpected token` and a suspended wallet-page navigation. These were not cleared by a completed final browser pass.
- The isolated browser journey observed registration, sign-in, marketplace listing, agent profile, task submission, and task details. A reload returned the same completed task `b79242ee-79be-493b-bfe7-f40d3cbf8d3b` and three completed steps. SQLite recorded one completed task and three completed execution jobs. The provider reported dependency context absent for step 1 and present for steps 2 and 3.
- Screenshots: [desktop](test-evidence/landing-1440.png), [tablet](test-evidence/landing-768.png), [mobile before navigation fix](test-evidence/landing-390.png), [API docs](test-evidence/api-docs.png), [marketplace](test-evidence/marketplace.png), [Playground after refresh](test-evidence/playground-persisted.png).

## Local chain evidence

Anvil was bound to `127.0.0.1:18546`, chain 31337. The verification used local test accounts and MockUSDC. The indexer waited for two additional blocks, then stored both funding receipts. Token balances changed by 85 / 10 / 5 test units after settlement and the second escrow returned 100 test units to its client after expiry. A repeat scan left all three payout credits unchanged.

- MockUSDC: `0x5FbDB2315678afecb367f032d93F642f64180aa3`
- AgentRegistry: `0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512`
- AgentMarketplace: `0x9fE46736679d2D9a65F0992F2272dE9f3c7fa6e0`
- Funding: `0x7f5fe8d1175729ea4ce571d82342f2a4db1559f8e0f7e792444f0f5e3c28d371`, `0x2acdf3dd89fcf7e012a0a60ddbaa8e2b37d436cd42a3139a56df7b3c555fd6a6`
- Settlement: `0xf95a82765d622c6cb0c3c234dd78d6097f0264b6e3e79ec0ff8020da378118af`
- Refund: `0x37f263aa8db2579157ee6ec7299d25265ebf79e098243f6cbbf8ab5f311a106f`

The chain was ephemeral. These addresses and receipts belong to that run. Reorganization recovery was not exercised.

## Commands and results

Run from the project root unless noted.

```sh
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8001
cd frontend && npm run dev -- --hostname 127.0.0.1 --port 3001
ENVIRONMENT=testing .venv/bin/python -m pytest -q --tb=short
ENVIRONMENT=testing REDIS_URL= .venv/bin/python -m pytest -q --ignore=tests/test_docker_workspaces.py --tb=short
ENVIRONMENT=testing .venv/bin/python -m pytest -q tests/test_docker_workspaces.py --tb=short
cd contracts && ./node_modules/.bin/hardhat test
anvil --host 127.0.0.1 --port 18546 --chain-id 31337 --silent
PYTHONPATH=. .venv/bin/python tests/manual/local_chain.py
PYTHONPATH=. .venv/bin/python tests/manual/browser_backend.py
node tests/manual/browser_smoke.cjs
node tests/manual/browser_journey.cjs
```

- The initial Python run recorded **73 passed, 11 failed**. The SIWE fixtures used a hard-coded domain, an old API test expected a fake model success and unfunded credit, and the sandbox prevented Docker socket access.
- After the test-fixture fixes, **81 non-Docker tests passed**. All **4 Docker tests passed** in their separate run. The Hardhat suite reported **8 passing**. A TypeScript check passed before the final responsive changes. No final combined or browser rerun result was observed after the interruption.
- The browser scripts accept `PLAYWRIGHT_MODULE` when Playwright is outside the project. The journey requires the isolated fixture backend on 8002 and a temporary frontend API URL pointing to that server. The frontend setting was restored to 8001 afterward. The manual scripts are copies of the probes used in this session with portable Playwright module resolution.

## Remaining live credentials and verification

Set `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` for a published agent using that provider. GitHub App variables are `GITHUB_APP_ID`, `GITHUB_APP_SLUG`, `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_CLIENT_SECRET`, and `GITHUB_APP_PRIVATE_KEY`. Keep the key server-side and configure the trusted callback at `/api/v1/github/callback`. Validate installation ownership before use with private or multi-user repositories. [GitHub App user authorization](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app)

No real pull request, public-chain transaction, or live provider call was made. The frontend, backend, and Anvil ports were no longer listening at the post-interruption check.
