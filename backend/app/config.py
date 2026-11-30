"""Settings loaded from environment variables.

Locally they come from backend/.env; on Cloud Run they are set on the service.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent

# Load backend/.env if it exists (it never exists on Cloud Run, which is fine).
load_dotenv(BACKEND_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    groq_api_key: str
    database_url: str
    chat_model: str
    embedding_model: str
    backup_model: str
    embedding_dim: int = 768


def get_settings() -> Settings:
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        database_url=os.getenv("DATABASE_URL", ""),
        chat_model=os.getenv("CHAT_MODEL", "gemini-3.8-flash"),
        embedding_model=os.getenv("EMBEDDING_MODEL", "gemini-embedding-2"),
        backup_model=os.getenv("BACKUP_MODEL", "openai/gpt-oss-120b"),
    )
