import os
import json
from pathlib import Path
import logging
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

logger = logging.getLogger("agentchain.config")

_amoy_deployments = {}
_deployments_path = Path(__file__).resolve().parent.parent / "contracts" / "deployments" / "amoy.json"
if _deployments_path.exists():
    try:
        with open(_deployments_path, "r") as _f:
            _amoy_deployments = json.load(_f)
    except Exception as _e:
        logger.warning(f"Could not load amoy.json: {_e}")

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=True,
        env_file=".env",
        extra="allow"
    )

    PROJECT_NAME: str = "AgentChain Enterprise Platform API"
    VERSION: str = "2.0.0"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")
    DEBUG: bool = os.getenv("DEBUG", "false").lower() == "true"

    # Optional Startup Admin Bootstrap (safe no-op when unset)
    BOOTSTRAP_ADMIN_EMAIL: str = os.getenv("BOOTSTRAP_ADMIN_EMAIL", "")
    BOOTSTRAP_ADMIN_PASSWORD: str = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "")
    BOOTSTRAP_ADMIN_NAME: str = os.getenv("BOOTSTRAP_ADMIN_NAME", "Platform Governance Admin")
    BOOTSTRAP_ADMIN_RESET: bool = os.getenv("BOOTSTRAP_ADMIN_RESET", "false").lower() == "true"

    # Security & JWT Authentication
    SECRET_KEY: str = os.getenv("SECRET_KEY", "agentchain-enterprise-super-secret-key-32bytes!")
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440")) # 24 hours
    SIWE_NONCE_EXPIRE_SECONDS: int = int(os.getenv("SIWE_NONCE_EXPIRE_SECONDS", "300")) # 5 minutes

    # SIWE Specifications
    SIWE_DOMAIN: str = os.getenv("SIWE_DOMAIN", "agentchain.ai")
    SIWE_URI: str = os.getenv("SIWE_URI", "https://agentchain.ai")
    SUPPORTED_CHAIN_IDS: List[int] = [1, 137, 80002, 11155111, 31337, 84532, 421614, 11155420]

    # Database
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        "sqlite+aiosqlite:///./agentchain.db"
    )
    DATABASE_ECHO: bool = False

    # Redis Cache & Nonce Store
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    # Vector DB (Qdrant)
    QDRANT_HOST: str = os.getenv("QDRANT_HOST", "localhost")
    QDRANT_PORT: int = int(os.getenv("QDRANT_PORT", "6333"))
    QDRANT_COLLECTION: str = "agentchain_knowledge"

    # AI Model Provider Keys
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "")
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
    GOOGLE_API_KEY: str = os.getenv("GOOGLE_API_KEY", "")
    GOOGLE_MODEL: str = os.getenv("GOOGLE_MODEL", "gemini-2.0-flash")
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    GROQ_MODEL: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
    OPENROUTER_MODEL: str = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free")
    OLLAMA_BASE_URL: str = ""
    OLLAMA_MODEL: str = "qwen2.5:1.5b"
    FRONTEND_URL: str = "http://localhost:3000"
    BACKEND_URL: str = "http://localhost:8000"

    # GitHub App Credentials (Multi-Tenant Integration)
    GITHUB_APP_ID: str = ""
    GITHUB_APP_CLIENT_ID: str = ""
    GITHUB_APP_CLIENT_SECRET: str = ""
    GITHUB_APP_PRIVATE_KEY: str = ""
    GITHUB_APP_SLUG: str = ""

    @property
    def is_github_app_configured(self) -> bool:
        """Returns True when GitHub App credentials are configured."""
        if not self.GITHUB_APP_ID or not self.GITHUB_APP_CLIENT_ID or not self.GITHUB_APP_SLUG:
            return False
        if not self.GITHUB_APP_CLIENT_SECRET or not self.GITHUB_APP_PRIVATE_KEY:
            return False
        if "BEGIN" not in self.GITHUB_APP_PRIVATE_KEY:
            return False
        return True

    ORCHESTRATION_WORKER_ENABLED: bool = True
    ORCHESTRATION_POLL_SECONDS: float = Field(default=1.0, gt=0)
    WORKSPACE_CLOUD_FALLBACK: bool = os.getenv("WORKSPACE_CLOUD_FALLBACK", "false").lower() == "true"
    ALLOW_DEMO_TOPUP: bool = os.getenv("ALLOW_DEMO_TOPUP", "false").lower() == "true"

    # Blockchain & Smart Contracts
    POLYGON_RPC_URL: str = os.getenv("POLYGON_RPC_URL", "https://polygon-amoy-bor-rpc.publicnode.com")
    CHAIN_ID: int = int(os.getenv("CHAIN_ID", "80002")) # Polygon Amoy Testnet
    MARKETPLACE_CONTRACT_ADDRESS: str = os.getenv(
        "MARKETPLACE_CONTRACT_ADDRESS",
        _amoy_deployments.get("AgentMarketplace", "0x33b0709B52e782aB9576B6044132E65A3AF5206E")
    )
    REGISTRY_CONTRACT_ADDRESS: str = os.getenv(
        "REGISTRY_CONTRACT_ADDRESS",
        _amoy_deployments.get("AgentRegistry", "0x8218bDB16D7E71d4F51D31D6F0e919C1302CD6d1")
    )
    SETTLEMENT_ORACLE_PRIVATE_KEY: str = os.getenv("SETTLEMENT_ORACLE_PRIVATE_KEY", "")

    BLOCKCHAIN_INDEXER_ENABLED: bool = False
    INDEXER_START_BLOCK: int = Field(default=1, ge=1)

    # Event Indexer Configuration
    INDEXER_POLL_INTERVAL_SECONDS: float = float(os.getenv("INDEXER_POLL_INTERVAL_SECONDS", "2.0"))
    CONFIRMATION_DEPTH: int = int(os.getenv("CONFIRMATION_DEPTH", "2"))
    REORG_LIMIT: int = int(os.getenv("REORG_LIMIT", "20"))
    MAX_RPC_RETRIES: int = int(os.getenv("MAX_RPC_RETRIES", "5"))

    # Revenue Split Basis Points (Total = 10000 BPS = 100%)
    DEV_SPLIT_BPS: int = 8500 # 85%
    STAKER_SPLIT_BPS: int = 1000 # 10%
    DAO_SPLIT_BPS: int = 500 # 5%

    # CORS Allowed Origins
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://localhost:8000",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:8000",
    ]

    def validate_security(self) -> None:
        """Validates configuration security constraints, failing fast on insecure defaults."""
        if self.ENVIRONMENT == "production":
            if "super-secret" in self.SECRET_KEY or len(self.SECRET_KEY) < 32:
                raise ValueError("CRITICAL SECURITY RISK: Insecure or default SECRET_KEY in production mode!")
            if "sqlite" in self.DATABASE_URL:
                raise ValueError("CRITICAL SECURITY RISK: SQLite database is prohibited in production. Use PostgreSQL.")
            if not self.REDIS_URL:
                raise ValueError("CRITICAL SECURITY RISK: REDIS_URL must be configured in production.")
            if "*" in self.CORS_ORIGINS:
                raise ValueError("CRITICAL SECURITY RISK: Wildcard CORS origin is prohibited in production.")
            if self.MARKETPLACE_CONTRACT_ADDRESS == "0x0000000000000000000000000000000000000000":
                raise ValueError("CRITICAL SECURITY RISK: Unconfigured MARKETPLACE_CONTRACT_ADDRESS in production.")
            if not self.SETTLEMENT_ORACLE_PRIVATE_KEY:
                raise ValueError("CRITICAL SECURITY RISK: SETTLEMENT_ORACLE_PRIVATE_KEY must be configured in production.")

settings = Settings()
settings.validate_security()

# Emit a loud warning at startup if GitHub App is not properly configured
if not settings.is_github_app_configured:
    logger.warning(
        "[AgentChain] GitHub App credentials are missing. "
        "Live GitHub connection requires explicit configuration. "
        "To enable real GitHub OAuth, set: GITHUB_APP_ID, GITHUB_APP_SLUG, GITHUB_APP_CLIENT_ID, "
        "GITHUB_APP_CLIENT_SECRET, GITHUB_APP_PRIVATE_KEY environment variables."
    )

