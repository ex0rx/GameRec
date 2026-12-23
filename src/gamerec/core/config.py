# src/gamerec/core/config.py

import re
from ipaddress import IPv6Address
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "GameRec"
    environment: str = "development"
    database_url: str
    steam_api_key: str
    steamid64_test: str | None = None
    manual_library_sync_cooldown_seconds: int = Field(default=60, gt=0)
    library_sync_core_timeout_seconds: float | None = Field(default=None, gt=0)
    library_sync_metadata_timeout_seconds: float | None = Field(default=None, gt=0)
    embeddings_model_name: str
    embeddings_model_revision: str
    embeddings_vector_size: int = 384
    embedding_service_url: str = "http://embeddings:8100"
    query_embedding_provider: Literal["http", "qdrant"] = "http"
    qdrant_host: str = "qdrant"
    qdrant_port: int = 6333
    qdrant_url: str | None = None
    qdrant_api_key: SecretStr | None = None
    qdrant_game_collection: str
    ollama_base_url: str = "http://ollama:11434"
    ollama_model: str = "qwen3:4b-instruct"
    ollama_connect_timeout: float = Field(default=5.0, gt=0)
    ollama_generation_timeout: float = Field(default=180.0, gt=0)
    explanation_provider: Literal["ollama", "groq"] = "ollama"
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-20b"
    groq_timeout_seconds: float = Field(default=20.0, gt=0, le=45)
    groq_max_concurrent_requests: int = Field(default=2, gt=0, le=8)
    redis_url: str = "redis://redis:6379/0"
    redis_timeout_seconds: float = Field(default=0.1, gt=0)
    explanation_cache_enabled: bool = False
    explanation_cache_ttl_seconds: int = Field(default=3600, gt=0)
    explanation_cache_version: str = Field(
        default="v1", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    auth_enabled: bool = False
    auth_public_base_url: str | None = None
    auth_frontend_origin: str | None = None
    auth_success_path: str = "/"
    auth_session_ttl_seconds: int = Field(default=604800, gt=0)
    auth_login_ttl_seconds: int = Field(default=600, gt=0)
    auth_cookie_secure: bool = True
    auth_session_cookie_name: str = "gamerec_session"
    auth_login_cookie_name: str = "gamerec_login"

    @model_validator(mode="after")
    def validate_providers(self) -> "Settings":
        if self.qdrant_url:
            try:
                url = urlsplit(self.qdrant_url)
                port = url.port
            except ValueError:
                raise ValueError("Invalid Qdrant cloud URL") from None
            if (
                url.scheme != "https"
                or not url.hostname
                or port == 0
                or url.username is not None
                or url.password is not None
                or url.path not in {"", "/"}
                or url.query
                or url.fragment
                or not self.qdrant_api_key
                or not self.qdrant_api_key.get_secret_value().strip()
            ):
                raise ValueError("Qdrant cloud requires an HTTPS origin and API key")
        elif self.qdrant_api_key or self.query_embedding_provider == "qdrant":
            raise ValueError("Qdrant cloud settings require QDRANT_URL")
        if self.query_embedding_provider == "qdrant" and (
            self.embeddings_model_name.lower()
            not in {"all-minilm-l6-v2", "sentence-transformers/all-minilm-l6-v2"}
            or self.embeddings_vector_size != 384
        ):
            raise ValueError("Qdrant query inference requires 384-dimensional MiniLM")
        if self.explanation_provider == "groq":
            if (
                not self.groq_api_key
                or not self.groq_api_key.get_secret_value().strip()
            ):
                raise ValueError("Groq requires an API key")
            if self.explanation_cache_enabled:
                raise ValueError("Disable the Ollama explanation cache when using Groq")
        if self.environment == "production" and (
            (self.library_sync_core_timeout_seconds or 60)
            + (self.library_sync_metadata_timeout_seconds or 15)
            > 90
        ):
            raise ValueError("Production library sync requires a budget up to 90s")
        return self

    @model_validator(mode="after")
    def validate_auth(self) -> "Settings":
        if not self.auth_enabled:
            return self
        for name in (self.auth_session_cookie_name, self.auth_login_cookie_name):
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", name) is None:
                raise ValueError(
                    "Authentication cookie base names must be simple identifiers"
                )
        if self.auth_session_cookie_name == self.auth_login_cookie_name:
            raise ValueError("Authentication cookies must have distinct names")
        if re.fullmatch(r"/(?:[A-Za-z0-9_-]+/?)*", self.auth_success_path) is None:
            raise ValueError("Authentication success path must be a local path")
        urls = []
        for value, origin_only in (
            (self.auth_public_base_url, False),
            (self.auth_frontend_origin, True),
        ):
            if (
                not value
                or not value.isascii()
                or any(ord(c) <= 32 or ord(c) == 127 for c in value)
            ):
                raise ValueError("Authentication requires explicit trusted URLs")
            try:
                parsed = urlsplit(value)
                port = parsed.port
            except ValueError:
                raise ValueError("Invalid authentication URL") from None
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or "\\" in value
                or re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?", parsed.path) is None
                or (origin_only and parsed.path not in {"", "/"})
            ):
                raise ValueError("Invalid authentication URL")
            host = parsed.hostname.lower()
            if "%" in host or port == 0:
                raise ValueError("Invalid authentication host")
            if ":" in host:
                IPv6Address(host)
            elif (
                re.fullmatch(
                    r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*",
                    host,
                )
                is None
            ):
                raise ValueError("Invalid authentication host")
            authority = f"[{host}]" if ":" in host else host
            if port is not None and port != (443 if parsed.scheme == "https" else 80):
                authority += f":{port}"
            urls.append(
                (
                    parsed,
                    urlunsplit(
                        (parsed.scheme, authority, parsed.path.rstrip("/"), "", "")
                    ),
                )
            )
        if self.auth_cookie_secure:
            if any(parsed.scheme != "https" for parsed, _ in urls):
                raise ValueError(
                    "HTTP authentication requires explicit local insecure-cookie configuration"
                )
        elif self.environment != "development" or any(
            parsed.scheme != "http"
            or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            for parsed, _ in urls
        ):
            raise ValueError(
                "Insecure authentication cookies are restricted to local HTTP development"
            )
        self.auth_public_base_url = urls[0][1]
        self.auth_frontend_origin = urls[1][1]
        return self

    @property
    def auth_callback_url(self) -> str:
        return f"{self.auth_public_base_url}/auth/steam/callback"

    @property
    def auth_realm(self) -> str:
        parsed = urlsplit(self.auth_public_base_url or "")
        return urlunsplit((parsed.scheme, parsed.netloc, "/", "", ""))

    @property
    def auth_success_url(self) -> str:
        return f"{self.auth_frontend_origin}{self.auth_success_path}"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )


settings = Settings()
