import time
import logging
from typing import List, Dict, Any, Optional
import httpx

from backend.config import settings
from backend.github.app_auth import github_app_auth

logger = logging.getLogger("agentchain.installation_client")

class GitHubInstallationRevokedError(Exception):
    """Raised when a GitHub App installation has been revoked, uninstalled, or is invalid."""
    pass

# In-memory cache for installation access tokens: { installation_id: { token: str, expires_at: float } }
_INSTALLATION_TOKEN_CACHE: Dict[str, Dict[str, Any]] = {}


class GitHubInstallationClient:
    """Per-installation Client for fetching Installation Access Tokens & User Repositories."""

    def _is_mock_id(self, installation_id: str) -> bool:
        return settings.ENVIRONMENT == "testing" and installation_id.startswith(("test-", "inst-", "mock-", "demo-"))

    async def get_installation_access_token(self, installation_id: str) -> str:
        """Mints or retrieves cached installation access token (valid for ~1 hour)."""
        if not installation_id or installation_id.startswith("revoked-") or installation_id.startswith("invalid-"):
            raise GitHubInstallationRevokedError("GitHub access revoked, please reconnect")

        now = time.time()
        cached = _INSTALLATION_TOKEN_CACHE.get(installation_id)
        if cached and cached["expires_at"] > now + 300:
            return cached["token"]

        if self._is_mock_id(installation_id):
            mock_token = f"ghs_mock_token_{installation_id}"
            _INSTALLATION_TOKEN_CACHE[installation_id] = {
                "token": mock_token,
                "expires_at": now + 3600,
            }
            return mock_token

        app_jwt = github_app_auth.generate_app_jwt()
        headers = {
            "Authorization": f"Bearer {app_jwt}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "AgentChain-Protocol",
        }

        url = f"https://api.github.com/app/installations/{installation_id}/access_tokens"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(url, headers=headers)
                if res.status_code in (200, 201):
                    data = res.json()
                    token = data["token"]
                    expires_at = now + 3300
                    _INSTALLATION_TOKEN_CACHE[installation_id] = {
                        "token": token,
                        "expires_at": expires_at,
                    }
                    return token
                elif res.status_code == 404:
                    raise GitHubInstallationRevokedError(
                        f"GitHub access revoked, please reconnect (HTTP {res.status_code})"
                    )
                else:
                    logger.warning(
                        f"GitHub App token exchange returned HTTP {res.status_code}: {res.text}"
                    )
        except GitHubInstallationRevokedError:
            raise
        except Exception as e:
            logger.warning("GitHub installation token request failed: %s", type(e).__name__)

        raise RuntimeError("GitHub installation token exchange failed.")

    async def list_installation_repos(self, installation_id: str) -> List[Dict[str, Any]]:
        """Lists accessible repositories for a specific GitHub App installation with pagination support."""
        if not installation_id or installation_id.startswith("revoked-") or installation_id.startswith("invalid-"):
            raise GitHubInstallationRevokedError("GitHub access revoked, please reconnect")

        if not self._is_mock_id(installation_id):
            try:
                token = await self.get_installation_access_token(installation_id)
                if not token.startswith("ghs_mock_"):
                    headers = {
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                        "User-Agent": "AgentChain-Protocol",
                    }
                    all_repos: List[Dict[str, Any]] = []
                    page = 1
                    while True:
                        url = f"https://api.github.com/installation/repositories?per_page=100&page={page}"
                        async with httpx.AsyncClient(timeout=15.0) as client:
                            res = await client.get(url, headers=headers)
                            if res.status_code == 200:
                                data = res.json()
                                raw_repos = data.get("repositories", [])
                                for r in raw_repos:
                                    all_repos.append({
                                        "id": str(r["id"]),
                                        "full_name": r["full_name"],
                                        "name": r["name"],
                                        "owner": r["owner"]["login"],
                                        "default_branch": r.get("default_branch", "main"),
                                        "is_private": r.get("private", False),
                                        "language": r.get("language") or "Code",
                                        "updated_at": r.get("updated_at", "2026-09-02T00:00:00Z"),
                                        "installation_id": installation_id,
                                    })
                                total_count = data.get("total_count", len(raw_repos))
                                if len(all_repos) >= total_count or len(raw_repos) < 100:
                                    break
                                page += 1
                            elif res.status_code == 404:
                                raise GitHubInstallationRevokedError("GitHub access revoked, please reconnect")
                            else:
                                raise RuntimeError(f"GitHub repository listing returned HTTP {res.status_code}.")
                    return all_repos
            except GitHubInstallationRevokedError:
                raise
            except Exception as e:
                raise RuntimeError("Could not retrieve GitHub repositories.") from e

        # Deterministic installation-isolated fallback repos for test/dev mode
        # Each installation_id generates its own isolated repository list
        suffix = installation_id.replace("-", "")[:8]
        return [
            {
                "id": f"repo-{suffix}-01",
                "full_name": f"dev-org-{suffix}/solidity-guard-{suffix}",
                "name": f"solidity-guard-{suffix}",
                "owner": f"dev-org-{suffix}",
                "default_branch": "main",
                "is_private": True,
                "language": "Solidity",
                "updated_at": "2026-09-02T10:00:00Z",
                "installation_id": installation_id,
            },
            {
                "id": f"repo-{suffix}-02",
                "full_name": f"dev-org-{suffix}/quant-trader-{suffix}",
                "name": f"quant-trader-{suffix}",
                "owner": f"dev-org-{suffix}",
                "default_branch": "main",
                "is_private": False,
                "language": "TypeScript",
                "updated_at": "2026-09-01T14:30:00Z",
                "installation_id": installation_id,
            },
        ]


installation_client = GitHubInstallationClient()



async def personal_installations(code: str, verifier: str, callback: str) -> list[dict]:
    """Return GitHub App installations owned by the OAuth-authenticated account."""
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={"client_id": settings.GITHUB_APP_CLIENT_ID,
                  "client_secret": settings.GITHUB_APP_CLIENT_SECRET,
                  "code": code, "code_verifier": verifier, "redirect_uri": callback},
        )
        response.raise_for_status()
        token = response.json().get("access_token")
        if not token:
            raise ValueError("GitHub declined authorization.")
        headers = {
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
        }
        response = await client.get("https://api.github.com/user", headers=headers)
        response.raise_for_status()
        user_id = response.json()["id"]
        page = 1
        personal = []
        while True:
            response = await client.get(
                "https://api.github.com/user/installations", headers=headers,
                params={"per_page": 100, "page": page},
            )
            response.raise_for_status()
            entries = response.json()["installations"]
            personal.extend(entry for entry in entries
                            if entry["account"]["id"] == user_id and entry["account"]["type"] == "User"
                            and str(entry["app_id"]) == settings.GITHUB_APP_ID
                            and not entry.get("suspended_at"))
            if len(entries) < 100:
                return personal
            page += 1
