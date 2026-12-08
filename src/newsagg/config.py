"""MODULE_CONTRACT: config.py
PURPOSE: typed settings from YAML, .env and environment variables.
LINKS: DESIGN §10, paths.py, CLAUDE.md (architecture rule 7)
INVARIANTS: other code does not read config files itself; it gets a ready Settings
    via get_settings() or an explicit argument.
KEYWORDS: settings, pydantic, YAML, .env, secrets, Settings, get_settings, defaults, parameters not constants
"""

from __future__ import annotations

from datetime import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from newsagg.paths import CONFIG_DIR, PROJECT_ROOT, PROMPTS_DIR

ReasoningEffort = Literal["none", "low", "medium", "high"]


class TelegramConfig(BaseModel):
    """PURPOSE: Telegram client parameters (ADR-0002)."""

    model_config = ConfigDict(hide_input_in_errors=True)

    session_path: Path = Path("data/telegram.session")
    pause_between_channels_sec: float = 1.0
    flood_sleep_threshold_sec: int = 120
    connect_timeout_sec: float = Field(default=8.0, gt=0)
    # Optional Telethon fallback proxy, used only after direct network failure.
    proxy: str | None = Field(default=None, repr=False)
    # Read only what is unread in Telegram itself (ADR-0012); otherwise the last `initial_backfill_days`
    # days for new channels, and everything newer than the watermark for known ones.
    unread_only: bool = True
    # Mark what was loaded as read in Telegram. The ONLY write to the account (ADR-0012).
    mark_read: bool = False
    # Load at most this many of the newest unread messages per channel; if there are more unread,
    # the channel is not marked as read (part of its unread was not loaded).
    max_unread_per_channel: int = 300
    # Stop fetching once this many posts are collected in one run; the rest stays unread and is
    # picked up by the next run. 0 - no limit.
    max_posts_per_run: int = 0


class UiConfig(BaseModel):
    """PURPOSE: application window parameters (ADR-0001)."""

    host: str = "127.0.0.1"
    port: int = 8765
    native: bool = True
    open_browser: bool = True  # when the window is not native, open a browser tab at start
    title: str = "Новостной агрегатор"


class AppConfig(BaseModel):
    """PURPOSE: general settings from config/app.yaml."""

    model_config = ConfigDict(hide_input_in_errors=True)

    timezone: str = "Europe/Moscow"
    day_boundary: time = time(0, 0)
    initial_backfill_days: int = 3
    max_catch_up_days: int = 14
    process_today: bool = True  # also process the current, not yet closed day (ADR-0012)
    database_path: Path = Path("data/newsagg.db")
    logs_dir: Path = Path("logs")
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)
    ui: UiConfig = Field(default_factory=UiConfig)


class StageConfig(BaseModel):
    """PURPOSE: per-stage LLM overrides; None means take the value from default_stage."""

    model: str | None = None
    reasoning_effort: ReasoningEffort | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    concurrency: int | None = None


class ResolvedStageConfig(BaseModel):
    """PURPOSE: effective LLM parameters of one stage, after merging with the defaults."""

    model: str
    reasoning_effort: ReasoningEffort | None
    temperature: float
    max_tokens: int
    concurrency: int


class LlamaCppLaunchConfig(BaseModel):
    """PURPOSE: opt-in launcher for an unauthenticated loopback router (ADR-0014)."""

    executable: Path
    models_preset: Path
    idle_sleep_sec: int = Field(default=300, gt=0)


class ModelsConfig(BaseModel):
    """PURPOSE: llama.cpp endpoints, models and per-stage settings (ADR-0014)."""

    model_config = ConfigDict(hide_input_in_errors=True)

    base_url: str = "http://127.0.0.1:8080/v1"
    api_key: str = Field(default="llama.cpp", repr=False)
    chat_model: str = "google/gemma-4-12b-qat"
    embedding_base_url: str | None = None
    embedding_api_key: str | None = Field(default=None, repr=False)
    embedding_model: str = "bge-m3"
    embedding_dim: Literal[1024] = 1024
    launch: LlamaCppLaunchConfig | None = None
    request_timeout_sec: float = 600
    max_retries: int = 2
    default_stage: StageConfig = Field(
        default_factory=lambda: StageConfig(
            reasoning_effort="none", temperature=0.1, max_tokens=800, concurrency=1
        )
    )
    stages: dict[str, StageConfig] = Field(default_factory=dict)

    @field_validator("base_url", "embedding_base_url")
    @classmethod
    def validate_endpoint(cls, value: str | None) -> str | None:
        """PURPOSE: normalize the OpenAI API root and reject embedded credentials."""
        if value is None:
            return None
        url = value.strip().rstrip("/")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            raise ValueError("Укажите корректный HTTP(S)-адрес API") from None
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
            or port == 0
        ):
            raise ValueError("Укажите HTTP(S)-адрес API без пароля, параметров или фрагмента")
        return url

    @property
    def embedding_endpoint(self) -> tuple[str, str]:
        """PURPOSE: share the chat token only when embeddings use the same endpoint."""
        url = self.embedding_base_url or self.base_url
        default_key = self.api_key if url.rstrip("/") == self.base_url.rstrip("/") else "llama.cpp"
        return url, self.embedding_api_key or default_key

    def for_stage(self, stage: str) -> ResolvedStageConfig:
        """PURPOSE: LLM parameters for one stage - `default_stage`, overridden by `stages[stage]`.
        INVARIANTS: a field that is None in both takes the fallback of this method: model - chat_model,
            temperature 0.1, max_tokens 800, concurrency 1; reasoning_effort stays None.

        Args:
            stage: stage name (`labeling`, `matching`, ...).
        """
        merged: dict[str, Any] = self.default_stage.model_dump(exclude_none=True)
        if stage in self.stages:
            merged.update(self.stages[stage].model_dump(exclude_none=True))
        return ResolvedStageConfig(
            model=merged.get("model") or self.chat_model,
            reasoning_effort=merged.get("reasoning_effort"),
            temperature=merged.get("temperature", 0.1),
            max_tokens=merged.get("max_tokens", 800),
            concurrency=merged.get("concurrency", 1),
        )


class PagesConfig(BaseModel):
    """PURPOSE: story pages, matching and links from config/pages.yaml (DESIGN §9.3-9.5)."""

    lookback_days: int | None = None
    recency_half_life_days: float = 30
    top_k: int = 5
    min_similarity: float = 0.40
    group_similarity: float = 0.55
    link_min_similarity: float = 0.40
    long_post_chars: int = 1500
    max_sources_full: int = 8
    interest_threshold: int = 7  # scale 1-10
    inline_citations: bool = True
    min_post_chars: int = 25
    # feed kinds are computed from the material types of a page's sources (DESIGN §3)
    news_material_types: list[str] = Field(default_factory=lambda: ["новость", "анонс"])
    article_material_types: list[str] = Field(
        default_factory=lambda: ["разбор", "мнение", "обзор", "исследование", "туториал"]
    )


class TagsConfig(BaseModel):
    """PURPOSE: tags and areas from config/tags.yaml (DESIGN §9.2)."""

    start_areas: list[str] = Field(default_factory=list)
    min_posts: int = 3
    descriptions: dict[str, str] = Field(default_factory=dict)


class VacanciesConfig(BaseModel):
    """PURPOSE: vacancy settings from config/vacancies.yaml (DESIGN §9.8)."""

    roles: list[str] = Field(default_factory=list)  # what counts as data science (goes into the prompt)
    # Posts with these words go to the vacancies stage even when labeling did not treat them as hiring posts
    internship_keywords: list[str] = Field(default_factory=list)
    max_post_chars: int = 6000
    # Window in which the same title and company count as one vacancy
    dedup_window_days: int = 14
    # A link found in this many posts of one channel is a shared service link ("all vacancies"),
    # not a vacancy page
    shared_link_min_posts: int = 3


class EventsConfig(BaseModel):
    """PURPOSE: prefilter and input budget for event extraction (DESIGN §9.12)."""

    keywords: list[str] = Field(default_factory=list)
    max_post_chars: int = Field(default=6000, gt=0)


class PoliticsConfig(BaseModel):
    """PURPOSE: political analysis settings from config/politics.yaml (DESIGN §9.7)."""

    disabled_techniques: list[str] = Field(default_factory=list)  # not checked at all
    style_techniques: list[str] = Field(default_factory=list)  # shown separately as "style"
    substantive_techniques: list[str] = Field(default_factory=list)  # style technique moved back to main
    max_techniques: int = 4  # most significant techniques per post
    max_post_chars: int = 3000


class Secrets(BaseSettings):
    """PURPOSE: credentials and optional proxy from the environment or the project's .env.
    INVARIANTS: environment variables take precedence; blank values are skipped.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )

    tg_api_id: int | None = Field(default=None, gt=0, repr=False)
    tg_api_hash: str | None = Field(default=None, repr=False)
    tg_proxy: str | None = Field(default=None, repr=False)
    newsagg_llm_api_key: str | None = Field(default=None, repr=False)
    newsagg_embedding_api_key: str | None = Field(default=None, repr=False)


class Settings(BaseModel):
    """PURPOSE: all application settings in one object, passed to the rest of the code (no re-reading)."""

    root: Path
    app: AppConfig
    models: ModelsConfig
    pages: PagesConfig
    tags: TagsConfig
    vacancies: VacanciesConfig
    events: EventsConfig = Field(default_factory=EventsConfig)
    politics: PoliticsConfig
    secrets: Secrets

    def resolve(self, path: Path) -> Path:
        """PURPOSE: absolute path; a relative path is taken from the project root."""
        return path if path.is_absolute() else self.root / path

    @property
    def db_path(self) -> Path:
        return self.resolve(self.app.database_path)

    @property
    def logs_dir(self) -> Path:
        return self.resolve(self.app.logs_dir)

    @property
    def telegram_session_path(self) -> Path:
        return self.resolve(self.app.telegram.session_path)

    @property
    def prompts_dir(self) -> Path:
        return PROMPTS_DIR if self.root == PROJECT_ROOT else self.root / "prompts"

    @property
    def instructions_dir(self) -> Path:
        return self.root / "config" / "instructions"


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data or {}


def load_settings(config_dir: Path = CONFIG_DIR, root: Path = PROJECT_ROOT) -> Settings:
    """PURPOSE: read and validate all YAML config files into one Settings object.
    INVARIANTS: missing YAML files use defaults; models.local.yaml overrides top-level model settings;
        environment variables and `root/.env` override YAML credentials and proxy.

    Args:
        config_dir: folder with the `*.yaml` files.
        root: project root for relative paths.

    Raises:
        pydantic.ValidationError: if a config section is invalid.
    """
    secrets = Secrets(_env_file=root / ".env")
    models = _read_yaml(config_dir / "models.yaml") | _read_yaml(config_dir / "models.local.yaml")
    if secrets.newsagg_llm_api_key:
        models["api_key"] = secrets.newsagg_llm_api_key
    if secrets.newsagg_embedding_api_key:
        models["embedding_api_key"] = secrets.newsagg_embedding_api_key
    app = AppConfig.model_validate(_read_yaml(config_dir / "app.yaml"))
    if secrets.tg_proxy:
        app.telegram.proxy = secrets.tg_proxy
    return Settings(
        root=root,
        app=app,
        models=ModelsConfig.model_validate(models),
        pages=PagesConfig.model_validate(_read_yaml(config_dir / "pages.yaml")),
        tags=TagsConfig.model_validate(_read_yaml(config_dir / "tags.yaml")),
        vacancies=VacanciesConfig.model_validate(_read_yaml(config_dir / "vacancies.yaml")),
        events=EventsConfig.model_validate(_read_yaml(config_dir / "events.yaml")),
        politics=PoliticsConfig.model_validate(_read_yaml(config_dir / "politics.yaml")),
        secrets=secrets,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """PURPOSE: process-wide settings, read once and cached (lru_cache, maxsize 1)."""
    return load_settings()
