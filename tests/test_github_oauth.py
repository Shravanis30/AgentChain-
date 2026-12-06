from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.auth_service.auth import auth_service
from backend.config import settings
from backend.db.models import GitHubInstallation, User
from backend.db.session import async_session_factory
from backend.main import app
from backend.routers import github


@pytest.mark.asyncio
async def test_github_callback_requires_bound_browser_and_verified_installation(monkeypatch):
    for setting, value in (
        ("ENVIRONMENT", "development"), ("GITHUB_APP_ID", "7"), ("GITHUB_APP_SLUG", "test"),
        ("GITHUB_APP_CLIENT_ID", "fixture"), ("GITHUB_APP_CLIENT_SECRET", "fixture"),
        ("GITHUB_APP_PRIVATE_KEY", "BEGIN fixture"), ("BACKEND_URL", "http://test"),
    ):
        monkeypatch.setattr(settings, setting, value)

    async with async_session_factory() as session:
        user = User(full_name="OAuth fixture")
        session.add(user)
        await session.flush()
        user_id = user.id
        session.add(GitHubInstallation(user_id=user_id, installation_id="26", account_login="unverified"))
        await session.commit()

    async def authorize(code, verifier, callback):
        assert code == "fixture-code"
        assert verifier
        assert callback == "http://test/api/v1/github/callback"
        return [{"id": 27, "account": {"login": "personal-fixture"}}]

    monkeypatch.setattr(github, "personal_installations", authorize)
    token = auth_service.create_access_token(user_id)
    headers = {"Authorization": f"Bearer {token}"}
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as browser:
        response = await browser.get("/api/v1/github/install", headers=headers)
        assert response.status_code == 200
        params = parse_qs(urlsplit(response.json()["install_url"]).query)
        assert params["code_challenge_method"] == ["S256"]
        state = params["state"][0]
        assert await auth_service.verify_jwt_token(state) is None

        request = {"code": "fixture-code", "state": state, "installation_id": "26"}
        async with AsyncClient(transport=transport, base_url="http://test") as other:
            rejection = await other.get("/api/v1/github/callback", params=request)
            assert "error=invalid_state" in rejection.headers["location"]

        response = await browser.post("/api/v1/github/installations/link", headers=headers,
                                      json={"installation_id": "26"})
        assert response.status_code == 403
        response = await browser.get("/api/v1/github/callback", params=request)
        assert "installed=true" in response.headers["location"]
        response = await browser.get("/api/v1/github/installations", headers=headers)
        assert [item["installation_id"] for item in response.json()] == ["27"]

    async with async_session_factory() as session:
        rows = (await session.scalars(select(GitHubInstallation).where(GitHubInstallation.user_id == user_id))).all()
        assert {row.installation_id for row in rows if row.verified_at} == {"27"}
        assert all(row.access_token is None for row in rows)


@pytest.mark.asyncio
async def test_repository_contents_uses_only_the_authorized_installation(monkeypatch):
    import httpx
    from backend.routers.github import RepositoryResponse, ReposListResponse

    async with async_session_factory() as session:
        user = User(full_name="Contents fixture")
        session.add(user)
        await session.flush()
        user_id = user.id
        await session.commit()

    allowed = RepositoryResponse(
        id="97", full_name="personal-fixture/demo", name="demo", owner="personal-fixture",
        default_branch="main", is_private=True, updated_at="", installation_id="27",
    )

    async def repositories(*, current_user, db):
        assert current_user.id == user_id
        return ReposListResponse(connected=True, installations=[], repos=[allowed])

    async def token(installation_id):
        assert installation_id == "27"
        return "fixture-only"

    seen = []

    def upstream(request):
        seen.append(str(request.url))
        assert request.headers["Authorization"] == "Bearer fixture-only"
        if request.url.path.endswith("/README.md"):
            return httpx.Response(200, json={
                "path": "README.md", "size": 5, "encoding": "base64", "content": "SGVsbG8=",
            })
        return httpx.Response(200, json=[{"name": "README.md", "path": "README.md", "type": "file"}])

    monkeypatch.setattr(github, "get_github_repos", repositories)
    monkeypatch.setattr(github.installation_client, "get_installation_access_token", token)
    headers = {"Authorization": f"Bearer {auth_service.create_access_token(user_id)}"}
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as api:
        client_type = httpx.AsyncClient
        monkeypatch.setattr(github.httpx, "AsyncClient",
                            lambda **kw: client_type(transport=httpx.MockTransport(upstream), **kw))
        endpoint = "/api/v1/github/contents"
        denied = await api.get(endpoint, headers=headers, params={"repository": "someone-else/private"})
        assert denied.status_code == 404
        bad_path = await api.get(endpoint, headers=headers,
                                 params={"repository": allowed.full_name, "path": "../README.md"})
        assert bad_path.status_code == 400
        folder = await api.get(endpoint, headers=headers, params={"repository": allowed.full_name})
        assert folder.json()["entries"][0]["name"] == "README.md"
        file = await api.get(endpoint, headers=headers,
                             params={"repository": allowed.full_name, "path": "README.md"})
        assert file.json() == {"path": "README.md", "text": "Hello"}
        assert len(seen) == 2


@pytest.mark.asyncio
async def test_github_callback_redirects_to_app_install_when_no_installations_exist(monkeypatch):
    for setting, value in (
        ("ENVIRONMENT", "development"), ("GITHUB_APP_ID", "7"), ("GITHUB_APP_SLUG", "agentchainapp"),
        ("GITHUB_APP_CLIENT_ID", "fixture"), ("GITHUB_APP_CLIENT_SECRET", "fixture"),
        ("GITHUB_APP_PRIVATE_KEY", "BEGIN fixture"), ("BACKEND_URL", "http://test"),
    ):
        monkeypatch.setattr(settings, setting, value)

    async with async_session_factory() as session:
        user = User(full_name="OAuth No Install")
        session.add(user)
        await session.flush()
        user_id = user.id
        await session.commit()

    async def empty_installations(code, verifier, callback):
        return []

    monkeypatch.setattr(github, "personal_installations", empty_installations)
    token = auth_service.create_access_token(user_id)
    headers = {"Authorization": f"Bearer {token}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as browser:
        res = await browser.get("/api/v1/github/install", headers=headers)
        assert res.status_code == 200
        state = parse_qs(urlsplit(res.json()["install_url"]).query)["state"][0]

        cb = await browser.get("/api/v1/github/callback", params={"code": "ok-code", "state": state})
        assert cb.status_code in (302, 307)
        location = cb.headers["location"]
        assert location.startswith("https://github.com/apps/agentchainapp/installations/new?")
        assert "state=" in location
