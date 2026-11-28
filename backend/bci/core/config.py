"""Application configuration from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    supabase_url: str | None = None
    supabase_service_role_key: str | None = None
    supabase_anon_key: str | None = None
    database_path: str = "data/processed/lab.sqlite3"
    thinkgear_host: str = "127.0.0.1"
    thinkgear_port: int = 13854
    serial_baud: int = 57600
    max_queue_size: int = 10000
    synthetic_mode: bool = False
    debug: bool = False

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            supabase_url=os.getenv("SUPABASE_URL"),
            supabase_service_role_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY"),
            supabase_anon_key=os.getenv("SUPABASE_ANON_KEY"),
            database_path=os.getenv("BCI_DATABASE_PATH", "data/processed/lab.sqlite3"),
            thinkgear_host=os.getenv("THINKGEAR_HOST", "127.0.0.1"),
            thinkgear_port=int(os.getenv("THINKGEAR_PORT", "13854")),
            serial_baud=int(os.getenv("SERIAL_BAUD", "57600")),
            max_queue_size=int(os.getenv("BCI_MAX_QUEUE_SIZE", "10000")),
            synthetic_mode=os.getenv("BCI_SYNTHETIC_MODE", "false").lower() == "true",
            debug=os.getenv("BCI_DEBUG", "false").lower() == "true",
        )