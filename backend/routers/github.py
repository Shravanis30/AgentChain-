import base64
import re
import secrets
import time
from urllib.parse import quote, urlencode, urlsplit

import httpx
import uuid
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete

import logging

from backend.config import settings
from backend.db.session import get_db
from backend.db.models import User, GitHubInstallation, utc_now
from backend.auth_service.rbac import get_current_user
from backend.github.app_auth import FLOW_TTL, github_app_auth
from backend.github.installation_client import installation_client, GitHubInstallationRevokedError, personal_installations

logger = logging.getLogger("agentchain.github")

router = APIRouter(prefix="/api/v1/github", tags=["GitHub Integration"])

# Per-user cache for repo listing (TTL 3 minutes)
_USER_REPOS_CACHE: Dict[str, Dict[str, Any]] = {}


class RepositoryResponse(BaseModel):
    id: str
    full_name: str
    name: str
    owner: str
    default_branch: str
    is_private: bool
    language: Optional[str] = None
    updated_at: str
    installation_id: Optional[str] = None


class GitHubInstallResponse(BaseModel):
    install_url: str
    state: str


class InstallationResponse(BaseModel):
    id: str
    installation_id: str
    account_login: str
    account_type: str
    avatar_url: Optional[str] = None
    created_at: str


class LinkInstallationRequest(BaseModel):
    installation_id: str


class ReposListResponse(BaseModel):
    connected: bool
    installations: List[InstallationResponse]
    repos: List[RepositoryResponse]


_FLOW_COOKIE = "agentchain_github_pkce"
_CONNECTED_ACCOUNTS = "/dashboard/settings/connected-accounts"


def _callback_url() -> str:
    return settings.BACKEND_URL.rstrip("/") + "/api/v1/github/callback"


def authorized_installations(user_id: str):
    query = select(GitHubInstallation).where(GitHubInstallation.user_id == user_id)
    if settings.ENVIRONMENT != "testing":
        query = query.where(GitHubInstallation.verified_at.is_not(None))
    return query.order_by(GitHubInstallation.created_at.desc())


@router.get("/install", response_model=GitHubInstallResponse)
async def get_github_install_url(
    response: Response,
    redirect_path: str = Query(_CONNECTED_ACCOUNTS),
    current_user: User = Depends(get_current_user),
):
    if (not redirect_path.startswith("/dashboard/") or "\\" in redirect_path
            or urlsplit(redirect_path).fragment):
        raise HTTPException(status_code=400, detail="Invalid GitHub return path.")
    if not settings.is_github_app_configured:
        if settings.ENVIRONMENT != "testing":
            raise HTTPException(status_code=503, detail="Configure the GitHub App credentials before connecting.")
        state = github_app_auth.generate_state_token(current_user.id, redirect_path)
        return GitHubInstallResponse(
            install_url=f"{settings.BACKEND_URL.rstrip('/')}/api/v1/github/dev-redirect?state={state}",
            state=state,
        )

    verifier = secrets.token_urlsafe(32)
    challenge = github_app_auth.challenge(verifier)
    state = github_app_auth.generate_state_token(current_user.id, redirect_path, challenge)
    is_https = _callback_url().startswith("https://")
    response.set_cookie(
        _FLOW_COOKIE, verifier, max_age=FLOW_TTL, httponly=True,
        samesite="none" if is_https else "lax",
        secure=is_https, path="/api/v1/github/callback",
    )
    response.headers["Cache-Control"] = "no-store"
    params = urlencode({"client_id": settings.GITHUB_APP_CLIENT_ID, "redirect_uri": _callback_url(),
                        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    return GitHubInstallResponse(install_url="https://github.com/login/oauth/authorize?" + params, state=state)


@router.get("/dev-redirect")
async def github_dev_redirect(
    state: str = Query(...),
    db: AsyncSession = Depends(get_db)
):
    """Seamless dev mode redirect endpoint when GITHUB_APP_SLUG is default/unconfigured."""
    if settings.ENVIRONMENT != "testing":
        raise HTTPException(status_code=503, detail="Development GitHub fixtures are available only in tests.")
    claims = github_app_auth.verify_state_token(state)
    if not claims or not claims.get("user_id"):
        return RedirectResponse(url=f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/settings/connected-accounts?installed=true", status_code=307)

    user_id = claims["user_id"]
    redirect_path = claims.get("redirect_path", "/dashboard/settings/connected-accounts")

    inst_id = f"inst-dev-{user_id[:8]}"
    stmt = select(GitHubInstallation).where(
        GitHubInstallation.user_id == user_id,
        GitHubInstallation.installation_id == inst_id
    )
    res = await db.execute(stmt)
    existing = res.scalar_one_or_none()

    if not existing:
        inst = GitHubInstallation(
            id=str(uuid.uuid4()),
            user_id=user_id,
            installation_id=inst_id,
            account_login=f"dev-github-{user_id[:6]}",
            account_type="User",
            github_username=f"dev-{user_id[:6]}",
            avatar_url="https://github.com/github.png"
        )
        db.add(inst)
        await db.commit()

    _USER_REPOS_CACHE.pop(user_id, None)

    join_char = "&" if "?" in redirect_path else "?"
    target_url = f"{settings.FRONTEND_URL.rstrip('/')}{redirect_path}{join_char}installed=true"
    return RedirectResponse(url=target_url, status_code=307)


@router.post("/connect-dev", status_code=status.HTTP_200_OK)
async def connect_dev_github(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Instantly links a dev/test GitHub installation for testing Repo-Backed agents."""
    if settings.ENVIRONMENT != "testing":
        raise HTTPException(status_code=503, detail="Development GitHub fixtures are available only in tests.")
    inst_id = f"inst-dev-{current_user.id[:8]}"
    stmt = select(GitHubInstallation).where(
        GitHubInstallation.user_id == current_user.id,
        GitHubInstallation.installation_id == inst_id
    )
    res = await db.execute(stmt)
    existing = res.scalar_one_or_none()

    if not existing:
        github_user = current_user.email.split("@")[0] if current_user.email else (current_user.full_name or f"dev-{current_user.id[:6]}")
        inst = GitHubInstallation(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            installation_id=inst_id,
            account_login=f"{current_user.full_name or 'dev'}-github".lower().replace(" ", "-"),
            account_type="User",
            github_username=github_user,
            avatar_url="https://github.com/github.png"
        )
        db.add(inst)
        await db.commit()

    _USER_REPOS_CACHE.pop(current_user.id, None)
    return {"status": "success", "message": "Development GitHub installation connected successfully."}


@router.get("/callback")
async def github_app_callback(
    request: Request,
    code: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    origin = settings.FRONTEND_URL.rstrip("/")
    claims = github_app_auth.verify_state_token(state) if state else None
    verifier = request.cookies.get(_FLOW_COOKIE)

    def redirect(path, params):
        separator = "&" if "?" in path else "?"
        response = RedirectResponse(origin + path + separator + urlencode(params))
        is_https = _callback_url().startswith("https://")
        response.delete_cookie(
            _FLOW_COOKIE, path="/api/v1/github/callback",
            secure=is_https, samesite="none" if is_https else "lax",
        )
        return response

    if not (claims and verifier and code and settings.is_github_app_configured
            and secrets.compare_digest(claims.get("challenge", ""), github_app_auth.challenge(verifier))):
        return redirect(_CONNECTED_ACCOUNTS, {"error": "invalid_state"})
    path = claims["redirect_path"]
    user_id = claims["user_id"]
    user = await db.get(User, user_id)
    if not user or not user.is_active:
        return redirect(_CONNECTED_ACCOUNTS, {"error": "invalid_state"})
    try:
        owned = await personal_installations(code, verifier, _callback_url())
    except (httpx.HTTPError, ValueError, KeyError):
        return redirect(path, {"error": "authorization_failed"})
    if not owned:
        if settings.GITHUB_APP_SLUG:
            next_verifier = secrets.token_urlsafe(32)
            next_challenge = github_app_auth.challenge(next_verifier)
            next_state = github_app_auth.generate_state_token(user_id, path, next_challenge)
            install_redirect = RedirectResponse(
                f"https://github.com/apps/{quote(settings.GITHUB_APP_SLUG, safe='')}/installations/new?{urlencode({'state': next_state})}"
            )
            is_https = _callback_url().startswith("https://")
            install_redirect.set_cookie(
                _FLOW_COOKIE, next_verifier, max_age=FLOW_TTL, httponly=True,
                samesite="none" if is_https else "lax",
                secure=is_https, path="/api/v1/github/callback",
            )
            install_redirect.headers["Cache-Control"] = "no-store"
            return install_redirect
        return redirect(path, {"error": "missing_installation_id"})

    for entry in owned:
        installation_id = str(entry["id"])
        account = entry["account"]
        installation = await db.scalar(
            select(GitHubInstallation).where(
                GitHubInstallation.user_id == user_id, GitHubInstallation.installation_id == installation_id,
            )
        )
        if installation is None:
            installation = GitHubInstallation(user_id=user_id, installation_id=installation_id)
            db.add(installation)
        installation.account_login = account["login"]
        installation.account_type = "User"
        installation.avatar_url = account.get("avatar_url")
        installation.verified_at = utc_now()
    await db.commit()
    _USER_REPOS_CACHE.pop(user_id, None)
    return redirect(path, {"installed": "true"})


@router.post("/installations/link", response_model=InstallationResponse)
async def link_github_installation(
    req: LinkInstallationRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    installation = await db.scalar(authorized_installations(current_user.id).where(
        GitHubInstallation.installation_id == req.installation_id,
    ))
    if installation is None:
        raise HTTPException(status_code=403, detail="Authorize this installation through GitHub first.")
    return InstallationResponse(
        id=installation.id, installation_id=installation.installation_id,
        account_login=installation.account_login, account_type=installation.account_type,
        avatar_url=installation.avatar_url, created_at=installation.created_at.isoformat(),
    )


@router.post("/installations/sync", response_model=List[InstallationResponse])
async def sync_github_installations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _USER_REPOS_CACHE.pop(current_user.id, None)
    return await list_my_installations(current_user=current_user, db=db)


@router.get("/repos", response_model=ReposListResponse)
async def get_github_repos(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Lists accessible GitHub repositories across all installations belonging strictly to the logged-in user."""
    now = time.time()
    cached = _USER_REPOS_CACHE.get(current_user.id)
    if cached and cached["expires_at"] > now:
        return cached["data"]

    installations = (await db.scalars(authorized_installations(current_user.id))).all()

    if not installations:
        empty_response = ReposListResponse(connected=False, installations=[], repos=[])
        _USER_REPOS_CACHE[current_user.id] = {"data": empty_response, "expires_at": now + 5}
        return empty_response

    active_installations: List[InstallationResponse] = []
    all_repos: List[RepositoryResponse] = []
    seen_ids = set()

    for inst in installations:
        try:
            repos = await installation_client.list_installation_repos(inst.installation_id)
            active_installations.append(
                InstallationResponse(
                    id=inst.id,
                    installation_id=inst.installation_id,
                    account_login=inst.account_login or inst.github_username or "connected-user",
                    account_type=inst.account_type or "User",
                    avatar_url=inst.avatar_url,
                    created_at=inst.created_at.isoformat()
                )
            )
            for r in repos:
                if r["id"] not in seen_ids:
                    seen_ids.add(r["id"])
                    all_repos.append(
                        RepositoryResponse(
                            id=r["id"],
                            full_name=r["full_name"],
                            name=r["name"],
                            owner=r["owner"],
                            default_branch=r["default_branch"],
                            is_private=r["is_private"],
                            language=r.get("language"),
                            updated_at=r["updated_at"],
                            installation_id=inst.installation_id
                        )
                    )
        except GitHubInstallationRevokedError:
            continue
        except RuntimeError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    if not active_installations:
        empty_response = ReposListResponse(connected=False, installations=[], repos=[])
        _USER_REPOS_CACHE[current_user.id] = {"data": empty_response, "expires_at": now + 60}
        return empty_response

    response_data = ReposListResponse(
        connected=True,
        installations=active_installations,
        repos=all_repos
    )

    _USER_REPOS_CACHE[current_user.id] = {"data": response_data, "expires_at": now + 180}
    return response_data


@router.get("/contents")
async def get_repository_contents(
    repository: str = Query(..., max_length=201),
    ref: str = Query("", max_length=255),
    path: str = Query("", max_length=1024),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    segments = path.split("/") if path else []
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or any(
        segment in {"", ".", ".."} or "\\" in segment for segment in segments + repository.split("/")
    ):
        raise HTTPException(status_code=400, detail="Invalid repository or file path.")
    available = await get_github_repos(current_user=current_user, db=db)
    repo = next((item for item in available.repos if item.full_name.lower() == repository.lower()), None)
    if repo is None or not repo.installation_id:
        raise HTTPException(status_code=404, detail="Repository is not available to this account.")
    try:
        token = await installation_client.get_installation_access_token(repo.installation_id)
        if token.startswith("ghs_mock_"):
            raise RuntimeError("Repository fixture does not provide live file contents.")
        suffix = "/" + "/".join(quote(segment, safe="") for segment in segments) if segments else ""
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"https://api.github.com/repos/{repo.full_name}/contents{suffix}",
                params={"ref": ref or repo.default_branch},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                         "X-GitHub-Api-Version": "2026-03-10"},
            )
            if response.status_code == 404:
                raise HTTPException(status_code=404, detail="This file or directory is unavailable.")
            if response.status_code == 403:
                raise HTTPException(status_code=403, detail="GitHub refused access to this repository content.")
            response.raise_for_status()
            payload = response.json()
    except GitHubInstallationRevokedError as exc:
        raise HTTPException(status_code=403, detail="GitHub access was revoked. Reconnect the account.") from exc
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="GitHub contents could not be retrieved.") from exc
    if isinstance(payload, list):
        return {"entries": [
            {"name": item["name"], "path": item["path"], "type": item["type"]}
            for item in payload if item["type"] in {"file", "dir"}
        ]}
    text = None
    if payload.get("encoding") == "base64" and payload.get("size", 64001) <= 64000:
        try:
            text = base64.b64decode(payload["content"]).decode("utf-8")
        except (ValueError, UnicodeError):
            pass
    return {"path": payload.get("path"), "text": text}


@router.get("/installations", response_model=List[InstallationResponse])
async def list_my_installations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Lists all active GitHub App installations for the authenticated user."""
    installations = (await db.scalars(authorized_installations(current_user.id))).all()

    return [
        InstallationResponse(
            id=inst.id,
            installation_id=inst.installation_id,
            account_login=inst.account_login or inst.github_username or "connected-user",
            account_type=inst.account_type or "User",
            avatar_url=inst.avatar_url,
            created_at=inst.created_at.isoformat()
        )
        for inst in installations
    ]


@router.delete("/installations/{installation_db_id}", status_code=status.HTTP_200_OK)
async def disconnect_github_installation(
    installation_db_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Disconnects a GitHub App installation record for the authenticated user."""
    stmt = select(GitHubInstallation).where(
        GitHubInstallation.id == installation_db_id,
        GitHubInstallation.user_id == current_user.id
    )
    res = await db.execute(stmt)
    inst = res.scalar_one_or_none()

    if not inst:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="GitHub installation not found or does not belong to your account."
        )

    await db.delete(inst)
    await db.commit()

    # Invalidate cache
    _USER_REPOS_CACHE.pop(current_user.id, None)

    return {"status": "success", "message": "GitHub installation disconnected successfully."}
