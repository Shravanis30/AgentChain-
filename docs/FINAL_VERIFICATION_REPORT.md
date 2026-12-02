# AgentChain-Orchestrated verification

18 November 2026. Verification used this checkout, an isolated Chrome profile, local test databases, and Anvil chain 31337. The browser workflow used a deliberately labeled deterministic provider. Live GitHub authorization and external model calls require separately authorized credentials.

## Prioritized audit

| Priority | Confirmed root cause | Affected area | Resolution |
|---|---|---|---|
| P0 | App-wide GitHub installations and a caller-supplied ID could be used as proof of ownership. OAuth state shared JWT signing infrastructure without a distinct audience | `backend/routers/github.py`, `backend/github/app_auth.py`, `backend/auth_service/auth.py` | Added OAuth PKCE, a browser-bound verifier, scoped claims, and verified personal ownership. Older installation rows require reconnection |
| P0 | Paid UI generated a contract-side task identifier without a matching task or escrow record, and advanced before wallet receipts | `backend/routers/tasks.py`, `backend/blockchain/indexer.py`, `frontend/components/marketplace/HireAgentModal.tsx` | Prepare the task and escrow together, validate the registered wallet and version, wait for receipts, and let confirmed funding release the worker |
| P0 | Wallet billing, repo builds, and the Docker failure path could display synthetic success | `frontend/components/dashboard`, `backend/build_engine`, `backend/api/v1/workspaces.py` | Read indexed escrow records, fetch real authorized GitHub source, report unavailable builders, and return a Docker error when startup fails |
| P1 | SQLite queue leasing selected a job before updating it, and idempotent submissions could race a uniqueness constraint | `backend/orchestrator/queue.py`, `backend/routers/tasks.py` | One database claim statement, PostgreSQL row locking, idempotency conflict recovery and a real concurrent PostgreSQL fixture |
| P1 | Fresh Alembic upgrade tried to alter GitHub tables absent from its revision chain | `alembic/versions/007_fix_b2_github_installations.py`, `008_verify_github_installations.py` | Repair the fresh-schema branch and add the ownership verification field |
| P1 | The build status route referenced `BuildJob` without importing it, producing an HTTP 500 that Chrome surfaced as a CORS failure | `backend/routers/agents.py` | Import the model, test the prompt-only status response, and repeat the browser creation flow |
| P1 | Redis cached an asynchronous connection across event loops. A fresh test run also relied on an existing developer database | `backend/auth_service/redis_client.py`, `tests/conftest.py` | Bind the client to its owning loop, close it on shutdown, and boot a separate test database |
| P1 | Settlement estimated gas without the sender and could broadcast after an estimator error | `backend/blockchain/transaction_service.py` | Estimate from the oracle address and require the expected chain before signing |
| P2 | Mobile header clipped navigation and the Playground had no discoverable workflow history | `frontend/components/navbar`, `frontend/app/agents`, `frontend/app/dashboard/tasks` | Responsive navigation, persisted task history, dependency details, and cancellation controls |

## Feature results

| Feature | Original Status | Fix Applied | Test Performed | Final Status |
|---|---|---|---|---|
| Desktop, tablet, 390 px and 320 px navigation | FAIL | Compact mobile menu and desktop secondary navigation | Chrome used all four sizes, asserted page width, and opened and closed mobile controls | PASS |
| Browser console and navigation on covered routes | FAIL | Fixed the prompt-only build status error and verified production-build assets | Chrome landing and authenticated route sweep captured no uncaught page exceptions, console errors, or unexpected request failures in the final standard run | PASS |
| Email registration, sign-in and logout | PASS | Loop-safe Redis and isolated test setup | Chrome completed sign-in and registration, then verified a protected route redirected after logout | PASS |
| Admin sign-in, role checks and user listing | NOT TESTED | Verified access-token scope and existing route gates | Chrome normal account redirected from admin pages and received API 403. Fixture admin received 200 and saw User Management | PASS |
| SIWE signature and nonce handling | PASS | Loop-safe Redis and isolated test setup | Python SIWE suite with signed challenges and replay checks | PASS |
| Profile edit, save and reload | NOT TESTED | Verified persisted endpoint and client | Chrome save and reload plus API readback | PASS |
| Marketplace list, profile and Playground | PASS | Workflow choices and persisted dependency output | Chrome fixture workflow and task endpoints | PASS |
| Prompt-only agent creation, validation and marketplace publication | FAIL | Repaired build status response during validation | Chrome created the agent and requested validation. Authenticated API published it and the browser opened the new listing | PASS |
| Agent Studio publication to a wallet-backed chain | BLOCKED | Existing on-chain publishing is separate from the paid-task profile | API publication tested. Browser signing for on-chain publication remains outstanding | BLOCKED |
| Task history and proof | NOT TESTED | Added dashboard history, execution dependencies, and status | Chrome selected the persisted result and matched its API proof | PASS |
| Single and sequential execution | PASS | Added selectable workflow shapes and stable claims | Single-step paid-task Anvil run and three-step browser workflow | PASS |
| Parallel and fork/join execution | NOT TESTED | Atomic leasing and persisted join scheduling | Two workers reached their provider barrier concurrently in PostgreSQL and a single join consumed both outputs | PASS |
| Worker retry and cancel | PASS | Retained retry state and cancellation fencing | Python worker tests | PASS |
| Worker process crash and recovery | NOT TESTED | Atomic lease recovery with a real subprocess fixture | PostgreSQL test killed a worker during a provider call, expired its lease, restarted workers, and asserted a single join execution | PASS |
| Docker workspace lifecycle | PASS | Removed success fallback when Docker fails | Chrome started and stopped a real container and verified its logs through the API. The Docker suite also tested runtime inspection, resource limits, removal and reconciliation | PASS |
| OAuth and installation ownership | BLOCKED | PKCE, verified account owner, and removal of blanket linking | Callback fixture exercises cookie, state, unauthorized ID, and ownership write | PASS |
| GitHub repository listing and contents with fixture | NOT TESTED | Scoped listing and contents API, with repository browser | Python fixtures verified authorized content and rejected access outside the authenticated installation | PASS |
| GitHub live connection and private files | BLOCKED | Scoped listing and contents API, with repository browser | Live App credentials unavailable | BLOCKED |
| GitHub repository-backed image build | FAIL | Real bounded archive retrieval, truthful error when builder absent | Fixture verifies failed build boundary with no fake digest | BLOCKED |
| GitHub draft PR creation | NOT IMPLEMENTED | Existing App workflow uses read-only contents. Write scope and publication workflow remain separate | None | NOT IMPLEMENTED |
| Anvil paid-task API, indexer and settlement | FAIL | Persisted funding intent, confirmation-gated worker and receipt-backed history | Local token approval, funding, single-step worker, generated oracle signing, settlement receipt and refund | PASS |
| Wallet and billing browser history lookup | FAIL | Replaced synthetic history with persisted escrow data | Chrome wallet and billing requested the financial API. The regular fixture account showed the empty state | PASS |
| Browser wallet funding and on-chain history | BLOCKED | Local chain profile and receipt-driven modal; wallet and billing now read the API | Browser extension signing through the paid modal was not exercised | BLOCKED |
| Browser wallet connect, SIWE signing and rejected signatures | BLOCKED | Local Anvil network profile and existing SIWE flow | Python exercised SIWE signature validation. The browser run used email authentication and had no signing wallet | BLOCKED |
| Settlement signer on the wrong RPC chain | NOT TESTED | Reject mismatched settlement chain before signing | Anvil returned chain 31337 to a signer configured for 80002. The call failed and the oracle nonce remained unchanged | PASS |
| Reverted settlement and ledger integrity | NOT TESTED | Verified the indexer applies emitted events | An unauthorized local transaction reverted with receipt status 0. Escrow states and the ledger stayed unchanged | PASS |
| Browser wallet on the wrong network | NOT TESTED | Paid modal checks the prepared intent's chain | Requires an interactive test-wallet session | BLOCKED |
| Chain reorganization rollback | NOT TESTED | The existing indexer retains confirmation gating and cursor rewind | No verified chain-ledger rollback test | NOT TESTED |
| Production OpenAI or Anthropic | BLOCKED | Missing credentials fail explicitly. Automated outputs remain labeled | Live provider keys unavailable | BLOCKED |
| Fresh and existing SQLite migration | FAIL | Repaired revision 007 and added ownership migration | Fresh SQLite upgrade to head, then additive migration of local data after a backup | PASS |
| Deployment dependency audit | NOT TESTED | Gathered npm runtime advisory results | npm audit reported 39 packages with advisories, including a direct critical Next.js finding | FAIL |

## Evidence and commands

Run project-root probes with the virtual environment and the prepared local test services. Chrome 157 ran using the installed Playwright package. Supply `PLAYWRIGHT_MODULE` when Playwright is installed outside the project.

```sh
ENVIRONMENT=testing ORCHESTRATION_POSTGRES_TEST_DSN=postgresql+asyncpg://postgres@127.0.0.1:15437/agentchain_qa .venv/bin/python -m pytest -q --tb=short
.venv/bin/python -m alembic upgrade head
(cd contracts && ./node_modules/.bin/hardhat test)
(cd contracts && ./node_modules/.bin/hardhat run scripts/deploy-local.js)
PYTHONPATH=. .venv/bin/python tests/manual/local_chain.py
(cd frontend && npm run build && ./node_modules/.bin/tsc --noEmit)
PYTHONPATH=. BROWSER_QA_ADMIN_FILE=/private/tmp/agentchain-browser-admin.json .venv/bin/python tests/manual/browser_backend.py
node tests/manual/browser_smoke.cjs
BROWSER_QA_DOCKER=1 BROWSER_QA_ADMIN_FILE=/private/tmp/agentchain-browser-admin.json node tests/manual/browser_journey.cjs
(cd frontend && npm audit --omit=dev)
```

- Python suite finished with **92 passed, 0 failed, 0 skipped**, and one Starlette TestClient deprecation warning. This includes four real Docker checks and the PostgreSQL concurrency and crash check.
- Hardhat finished with **8 passed, 0 failed**. Local deployment on Anvil chain 31337, the integrated Anvil probe, both production compilation and TypeScript checking, and both Playwright probes exited successfully.
- The responsive run verified 1440 × 900, 768 × 1024, 390 × 844, and 320 × 568. The authenticated run used a desktop viewport. [Desktop](test-evidence/final-landing-1440.png), [tablet](test-evidence/final-landing-768.png), [mobile](test-evidence/final-landing-390.png), and [320-pixel mobile](test-evidence/final-landing-320.png).
- The authenticated run captured the published listing, completed steps after reload, persisted task proof, wallet empty state, and admin listing. [Marketplace](test-evidence/final-marketplace.png), [Playground](test-evidence/final-playground-persisted.png), [Task History](test-evidence/final-task-history.png), [Wallet](test-evidence/final-wallet-empty.png), and [User Management](test-evidence/final-admin-users.png).
- The Docker browser run returned HTTP 201 with a real container ID, read the Docker-generated runtime log, and returned HTTP 200 on stop. The workspace row changed from `RUNNING` to `STOPPED`. [Running](test-evidence/final-workspace-running.png), [stopped](test-evidence/final-workspace-stopped.png).
- The integrated Anvil run settled task `1448d230-2a03-4a01-a4db-ebc46bb31587`. Funding receipt `0x78d3c06e04174e1b52a76a8a1b2e3db9f6a85bb75a8222f10e4fd5b88d644bdb`. Settlement receipt `0x0acc2fc518c07554f109ce32c4c44d8309b442fe2edc620a405ca4643dda5b98`. A separate expired escrow was refunded with receipt `0x101b69757a1e5032deb00b1cea2f239086d9ffd21698f44fb537af57da7543f1`. These receipts are on the local development chain.
- The baseline full Python suite reproduced Redis loop failures. The first clean migration reproduced missing GitHub schema. The first independent paid-task probe observed settlement pending before confirmation, then retrieved a successful receipt. The updated probe waited for that receipt before mining confirmations; the rerun indexed settlement successfully.
- Frontend runtime dependency audit: 10 moderate, 28 high, 1 critical. npm identifies a major Next.js upgrade for the direct critical finding. This is a local-verification build. Production rollout requires the dependency upgrade, an isolated builder, confirmation/reorganization validation, and credentialed integration tests.

## Configuration and scope

The local installation uses `.env` and `frontend/.env.local`. Test fixtures isolated their databases and never substituted their provider into the normal backend. The existing developer SQLite data was backed up to the ignored `agentchain-before-github-verification.db` before the additive ownership migration.

The browser fixture listens on 8002 and creates a new SQLite database. Use a new path for its generated admin credential file. Build its frontend with `NEXT_PUBLIC_API_URL=http://localhost:8002 npm run build` before starting port 3001. The regular backend listens on 8001. Start the normal frontend with a build that uses `frontend/.env.local` after finishing the fixture checks. The PostgreSQL test expects an empty disposable database at the DSN shown above.

See [local setup](LOCAL_ORCHESTRATION.md) for all required variables and the local chain profile. Real GitHub tests require a personal installation and the GitHub App ID, slug, client ID, client secret, and private key. Production model tests require an authorized provider key. Wallet signing requires a compatible test wallet. [GitHub App user authorization reference](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app)

Code changes are in backend authentication, GitHub routes and worker, orchestration queue and task routes, indexer and signer, workspace and finance APIs, Alembic migrations, and the corresponding Next.js dashboard, wallet, marketplace and browser regression scripts. No GitHub push, PR or public-chain transaction was performed.

## Changed files in the checkout

Screenshot paths are listed with their verification evidence above.

- `.env.example`
- `README.md`
- `alembic/versions/007_fix_b2_github_installations.py`
- `alembic/versions/008_verify_github_installations.py`
- `backend/agent_engine/llm_providers.py`
- `backend/api/v1/workspaces.py`
- `backend/auth_service/auth.py`
- `backend/auth_service/redis_client.py`
- `backend/blockchain/indexer.py`
- `backend/blockchain/transaction_service.py`
- `backend/build_engine/github_client.py`
- `backend/build_engine/worker.py`
- `backend/config.py`
- `backend/db/models.py`
- `backend/github/app_auth.py`
- `backend/github/installation_client.py`
- `backend/main.py`
- `backend/orchestrator/dag_builder.py`
- `backend/orchestrator/queue.py`
- `backend/orchestrator/worker.py`
- `backend/routers/agents.py`
- `backend/routers/financial.py`
- `backend/routers/github.py`
- `backend/routers/marketplace.py`
- `backend/routers/tasks.py`
- `contracts/scripts/deploy-local.js`
- `docs/BROWSER_TEST_REPORT.md`
- `docs/FINAL_VERIFICATION_REPORT.md`
- `docs/LOCAL_ORCHESTRATION.md`
- `frontend/app/(auth)/login/page.tsx`
- `frontend/app/agents/[id]/page.tsx`
- `frontend/app/dashboard/layout.tsx`
- `frontend/app/dashboard/rent/page.tsx`
- `frontend/app/dashboard/settings/connected-accounts/page.tsx`
- `frontend/app/dashboard/tasks/page.tsx`
- `frontend/components/agents/CreateAgentForm.tsx`
- `frontend/components/dashboard/BillingHistory.tsx`
- `frontend/components/dashboard/DeployForm.tsx`
- `frontend/components/dashboard/EarningsCard.tsx`
- `frontend/components/landing/PricingBlock.tsx`
- `frontend/components/marketplace/HireAgentModal.tsx`
- `frontend/components/navbar/Navbar.tsx`
- `frontend/lib/api-client.ts`
- `frontend/lib/api/marketplace.ts`
- `frontend/lib/contracts/agentMarketplace.ts`
- `frontend/lib/wagmi-config.ts`
- `tests/conftest.py`
- `tests/manual/browser_backend.py`
- `tests/manual/browser_journey.cjs`
- `tests/manual/browser_smoke.cjs`
- `tests/manual/local_chain.py`
- `tests/test_api_v2.py`
- `tests/test_auth_phase2.py`
- `tests/test_auth_siwe.py`
- `tests/test_github_build_e2e.py`
- `tests/test_github_oauth.py`
- `tests/test_indexer.py`
- `tests/test_orchestration_postgres.py`
- `tests/test_worker_phase5.py`
- `tests/test_workflow_phase5.py`
