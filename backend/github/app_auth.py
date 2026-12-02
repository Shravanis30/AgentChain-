import base64
import hashlib
import secrets
import time

import jwt

from backend.config import settings

STATE_AUDIENCE = "agentchain-github-oauth"
FLOW_TTL = 600


class GitHubAppAuthService:
    @staticmethod
    def generate_app_jwt() -> str:
        private_key = settings.GITHUB_APP_PRIVATE_KEY.replace("\\n", "\n")
        if not private_key:
            raise RuntimeError("GitHub App private key is not configured.")
        now = int(time.time())
        try:
            return jwt.encode(
                {"iat": now - 60, "exp": now + 480, "iss": settings.GITHUB_APP_ID},
                private_key, algorithm="RS256",
            )
        except jwt.PyJWTError as exc:
            raise RuntimeError("GitHub App private key is invalid.") from exc

    @staticmethod
    def challenge(verifier: str) -> str:
        return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def generate_state_token(
        self, user_id: str, redirect_path: str = "/dashboard/settings/connected-accounts",
        challenge: str = "",
    ) -> str:
        now = int(time.time())
        return jwt.encode(
            {"sub": user_id, "redirect_path": redirect_path, "challenge": challenge,
             "iat": now, "exp": now + FLOW_TTL, "jti": secrets.token_urlsafe(16),
             "aud": STATE_AUDIENCE},
            settings.SECRET_KEY, algorithm=settings.ALGORITHM,
        )

    @staticmethod
    def verify_state_token(state_token: str) -> dict | None:
        try:
            payload = jwt.decode(
                state_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM],
                audience=STATE_AUDIENCE, options={"require": ["sub", "exp", "jti"]},
            )
        except jwt.PyJWTError:
            return None
        return {**payload, "user_id": payload["sub"]}


github_app_auth = GitHubAppAuthService()
