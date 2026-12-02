import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import mkdtemp

path = Path(mkdtemp(prefix="agentchain-browser-db-")) / "qa.sqlite3"
os.environ.update({
    "ENVIRONMENT": "development",
    "DATABASE_URL": f"sqlite+aiosqlite:///{path}",
    "REDIS_URL": "",
    "SETTLEMENT_ORACLE_PRIVATE_KEY": "",
    "ORCHESTRATION_WORKER_ENABLED": "true",
    "BACKEND_URL": "http://localhost:8002",
})
import uvicorn
from backend.agent_engine.llm_providers import llm_provider_factory
from backend.main import app
from backend.cli.bootstrap_admin import run_bootstrap
from hashlib import sha256


class DeterministicBrowserTestProvider:
    async def generate_response(self, *, user_prompt, rag_context, **kwargs):
        await asyncio.sleep(1.25)
        dependency = "present" if rag_context else "none"
        digest = sha256(user_prompt.encode()).hexdigest()[:12]
        return {
            "output_text": f"[Deterministic test provider] Prompt {digest}; dependency output: {dependency}.",
            "total_tokens": 0, "cost_usdc": 0,
        }


llm_provider_factory.get_provider = lambda _name: DeterministicBrowserTestProvider()
admin_file = os.environ.get("BROWSER_QA_ADMIN_FILE")
if admin_file:
    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def browser_lifespan(app):
        async with original_lifespan(app):
            credentials = {"email": "browser-fixture-admin@example.com", "password": secrets.token_urlsafe(24)}
            await run_bootstrap(credentials["email"], credentials["password"], "Browser fixture admin")
            with os.fdopen(os.open(admin_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
                json.dump(credentials, file)
            yield

    app.router.lifespan_context = browser_lifespan

print(f"Isolated browser-test database: {path}", flush=True)
uvicorn.run(app, host="127.0.0.1", port=8002)
