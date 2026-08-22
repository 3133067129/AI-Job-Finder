"""Configuration management — loads .env and optional config.yaml."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Bootstrap: load .env from the project root
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


# ---------------------------------------------------------------------------
# Config models
# ---------------------------------------------------------------------------
class ScraperConfig(BaseModel):
    headless: bool = False
    max_pages: int = Field(default=3, ge=1, le=50)
    delay_min: float = Field(default=1.5, ge=0.5)
    delay_max: float = Field(default=4.0, ge=1.0)
    profile_dir: str = "profiles"
    browser_channel: str = "msedge"  # "msedge" | "chrome" | "" (playwright自带chromium)
    api_mode: str = "web"  # "web" (Playwright browser) | "api" (direct HTTP)
    # ── P3: proxy / IP rotation ──────────────────────────────────
    # Single proxy URL: "http://user:pass@host:port" or "socks5://host:port"
    proxy: str = ""
    # Multiple proxies for rotation (overrides single proxy if non-empty)
    proxy_list: list[str] = Field(default_factory=list)
    # ── 无人值守稳定化: code-37 自适应冷却退避 / --all 节奏保护 ──
    cooldown_base: float = Field(default=45.0, ge=5.0)      # 首次冷却秒数（指数翻倍）
    cooldown_cap: float = Field(default=600.0, ge=5.0)      # 冷却上限秒数（10 分钟）
    cooldown_max_retries: int = Field(default=6, ge=1, le=20)  # 连续失败上限 → 优雅停止
    cooldown_pages: int = Field(default=5, ge=0, le=50)     # --all 每 N 页强制休息 (0=关闭)
    cooldown_rest_min: float = Field(default=60.0, ge=0.0)  # 强制休息时长范围(秒)
    cooldown_rest_max: float = Field(default=120.0, ge=0.0)
    cooldown_auto_rerun: bool = True                        # 冷却耗尽后自动重跑
    cooldown_max_rounds: int = Field(default=2, ge=0, le=5)  # 最多重跑轮数（0=不重跑）
    cooldown_rerun_wait_min: float = Field(default=300.0, ge=0.0)  # 重跑间隔范围(秒)
    cooldown_rerun_wait_max: float = Field(default=600.0, ge=0.0)


class AnalyzerConfig(BaseModel):
    provider: str = "deepseek"  # "anthropic" | "deepseek"
    model: str = "deepseek-v4-pro"
    api_base_url: str = ""  # 留空则使用默认端点
    max_concurrent: int = Field(default=3, ge=1, le=10)
    max_retries: int = Field(default=3, ge=0, le=5)
    cache_results: bool = True


class UserProfile(BaseModel):
    skills: list[str] = Field(default_factory=list)
    target_roles: list[str] = Field(default_factory=list)
    expected_salary: str = ""
    preferred_cities: list[str] = Field(default_factory=list)
    resume_summary: str = ""


class AppConfig(BaseModel):
    scraper: ScraperConfig = ScraperConfig()
    analyzer: AnalyzerConfig = AnalyzerConfig()
    user_profile: UserProfile = UserProfile()


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------
def _load_yaml_config(path: Path) -> dict[str, Any]:
    """Load a YAML config file, returning an empty dict if it doesn't exist."""
    if path.exists():
        with open(path, "r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    return {}


def get_config() -> AppConfig:
    """Return the application configuration.

    Sources (later overrides earlier):
    1. Hard-coded defaults (AppConfig defaults)
    2. config.yaml in the project root
    """
    yaml_data = _load_yaml_config(PROJECT_ROOT / "config.yaml")
    return AppConfig(**yaml_data)


# ---------------------------------------------------------------------------
# Convenience helpers
# ---------------------------------------------------------------------------
def get_api_key(provider: str = "deepseek") -> str:
    """Return the API key for the given provider from environment.

    Lookup order for DeepSeek: DEEPSEEK_API_KEY → ANTHROPIC_API_KEY → error.
    Lookup order for Anthropic: ANTHROPIC_API_KEY → error.

    Set your key via .env file or environment variable:
        DEEPSEEK_API_KEY=sk-...
        ANTHROPIC_API_KEY=sk-ant-...
    """
    env_map = {
        "anthropic": ["ANTHROPIC_API_KEY"],
        "deepseek": ["DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY"],
    }
    env_vars = env_map.get(provider, ["DEEPSEEK_API_KEY"])
    for env_var in env_vars:
        key = os.getenv(env_var, "")
        if key:
            return key
    raise RuntimeError(
        "API key not set. Create a .env file with DEEPSEEK_API_KEY or ANTHROPIC_API_KEY.\n"
        "Example: echo DEEPSEEK_API_KEY=sk-... > .env"
    )


def get_db_path() -> Path:
    """Return the path to the SQLite database file."""
    data_dir = PROJECT_ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "aijobfinder.db"


def get_profiles_dir() -> Path:
    """Return the path for Playwright browser profiles.

    Respects scraper.profile_dir from config.yaml (relative paths are
    resolved against the project root). The field previously existed in
    the config model but was never consumed.
    """
    cfg = get_config()
    profile_rel = (cfg.scraper.profile_dir or "profiles").strip()
    profiles_dir = Path(profile_rel)
    if not profiles_dir.is_absolute():
        profiles_dir = PROJECT_ROOT / profile_rel
    profiles_dir.mkdir(parents=True, exist_ok=True)
    return profiles_dir
