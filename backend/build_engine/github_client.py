import io
import logging
import re
import tarfile
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit

import httpx
from typing import List, Dict, Any, Optional
from backend.github.installation_client import installation_client, GitHubInstallationRevokedError

logger = logging.getLogger("agentchain.github_client")

class GitHubClient:
    """Enterprise GitHub Client delegating per-installation token calls to InstallationClient."""

    def __init__(self):
        pass

    async def list_user_repos(self, user_id: str, installation_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists accessible repositories for a specific installation."""
        if not installation_id:
            logger.warning(f"[GitHubClient] No installation_id provided for user {user_id}")
            return []
        return await installation_client.list_installation_repos(installation_id)

    async def fetch_repository_files(self, repo_name: str, ref: str = "main", installation_id: Optional[str] = None) -> Dict[str, str]:
        """Fetches repository source files for container image compilation using per-installation token."""
        logger.info(f"[GitHubClient] Fetching shallow tree for {repo_name} @ {ref} (Installation: {installation_id})")

        if not installation_id:
            raise GitHubInstallationRevokedError("GitHub access revoked, please reconnect")

        # Mint/verify installation token for this specific installation at clone time
        token = await installation_client.get_installation_access_token(installation_id)
        logger.info(f"[GitHubClient] Successfully authenticated clone for installation {installation_id}")

        if not installation_client._is_mock_id(installation_id):
            return await self._download_source(repo_name, ref, token)
        if "solidity-guard" in repo_name.lower():
            return {
                "Dockerfile": "FROM python:3.11-slim\nWORKDIR /app\nCOPY . .\nCMD [\"python\", \"main.py\"]",
                "main.py": "print('Solidity Guard Sentinel Active')",
                "requirements.txt": "web3==6.11.1\nfastapi==0.111.0"
            }
        elif "quant-dag" in repo_name.lower() or "trader" in repo_name.lower():
            return {
                "main.go": "package main\nimport \"fmt\"\nfunc main() { fmt.Println(\"Quant Arbitrageur\") }",
                "go.mod": "module quant-dag\ngo 1.22"
            }

        return {
            "Dockerfile": "FROM node:20-alpine\nWORKDIR /app\nCOPY . .\nCMD [\"node\", \"index.js\"]",
            "index.js": "console.log('AgentChain Agent Running');"
        }

    @staticmethod
    async def _download_source(repo: str, ref: str, token: str) -> Dict[str, str]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or any(
            part in {".", ".."} for part in repo.split("/")
        ):
            raise ValueError("Invalid GitHub repository name.")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2026-03-10"}
        limit = 50 * 1024 * 1024
        async with httpx.AsyncClient(timeout=45) as client:
            response = await client.get(
                f"https://api.github.com/repos/{repo}/tarball/{quote(ref, safe='')}", headers=headers,
            )
            if response.status_code not in {301, 302, 307, 308}:
                raise RuntimeError(f"GitHub archive request returned HTTP {response.status_code}.")
            target = response.headers.get("location", "")
            destination = urlsplit(target)
            if destination.scheme != "https" or destination.netloc != "codeload.github.com":
                raise RuntimeError("Unexpected GitHub archive host.")
            raw = bytearray()
            async with client.stream("GET", target) as archive:
                archive.raise_for_status()
                async for chunk in archive.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > limit:
                        raise ValueError("Repository archive exceeds 50 MiB.")
        return GitHubClient._read_source_archive(raw)

    @staticmethod
    def _read_source_archive(raw: bytes | bytearray) -> Dict[str, str]:
        files = {}
        total = 0
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r|gz") as archive:
            for count, member in enumerate(archive, 1):
                path = PurePosixPath(member.name)
                if count > 5000 or path.is_absolute() or ".." in path.parts:
                    raise ValueError("Repository archive exceeds inspection limits or contains an invalid path.")
                if not member.isfile() or len(path.parts) < 2:
                    continue
                if member.size > 2 * 1024 * 1024:
                    continue
                total += member.size
                if total > 100 * 1024 * 1024:
                    raise ValueError("Repository contents exceed 100 MiB.")
                extracted = archive.extractfile(member)
                if extracted is None:
                    continue
                payload = extracted.read()
                try:
                    files[str(PurePosixPath(*path.parts[1:]))] = payload.decode("utf-8")
                except UnicodeDecodeError:
                    continue
        return files


github_client = GitHubClient()

