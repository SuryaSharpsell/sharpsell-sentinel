"""Loads config.toml (falls back to config.example.toml) from the repo root."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
STARTER_SUITE = Path(__file__).resolve().parent / "maestro" / "starter_admin"


def env(name: str) -> str | None:
    """SENTINEL_<name>, else the older TESTPILOT_<name> (Sentinel was called Test Pilot)."""
    return os.environ.get(f"SENTINEL_{name}") or os.environ.get(f"TESTPILOT_{name}") or None


@dataclass
class AppTarget:
    key: str
    label: str
    path: str
    environments: list[str]
    ids: list[str]
    run_app_ids: dict[str, str] = field(default_factory=dict)  # platform -> APP_ID for flows
    kind: str = "mobile"  # mobile: APK / iOS build / web URL | web: a web app with its own repo (the admin panel), URL only
    repo_path: Path | None = None  # web: its repo, used instead of app_repo_path
    code_path: str = ""  # web: folder step 5 searches for semantics IDs ("" = the whole repo)
    base_branch: str = ""  # web: branch step 9 starts testpilot/<feature> from ("" = the repo's current HEAD)
    login_env: dict[str, str] = field(default_factory=dict)  # name flows read -> env var that holds it for this app


@dataclass
class Settings:
    port: int
    app_repo_path: Path
    data_dir: Path
    anthropic_api_key_env: str
    figma_token_env: str
    notion_token_env: str
    models: dict[str, str]
    apps: dict[str, AppTarget] = field(default_factory=dict)
    maestro_version: str = ""
    maestro_suite: str = "Maestro"
    maestro_pass_env: list[str] = field(default_factory=lambda: ["LOGIN_EMAIL", "LOGIN_OTP"])
    maestro_web_screen_size: str = "1440x900"
    auto_boot: bool = True  # steps 7-8: start a simulator / emulator when none is running
    keep_awake: bool = True  # caffeinate while a step or run works, so the Mac doesn't sleep mid-run
    live_screen: bool = True  # steps 6-7: the AI may look at the booted device through Maestro's MCP server
    git_base_branch: str = ""
    login_env: dict[str, str] = field(default_factory=dict)  # set by for_app(): this app's own login variables
    starter_suite: Path | None = None  # set by for_app(): the suite to start from when the repo has none yet
    flows_code_path: str = ""  # app-repo folder step 5 searches for semantics IDs ("" = the whole repo)
    flows_priorities: list[str] = field(default_factory=lambda: ["P0"])  # cases steps 6-7 pick by default
    flows_max_cases: int = 0  # 0: no limit
    flows_tries: int = 5  # step 7: failed runs (each followed by a fix) before a platform is blocked
    flows_passes: int = 2  # step 7: suite runs in a row a flow must pass to count as passed
    flows_review: bool = True  # step 7 waits until a person approves the flows step 6 wrote
    ai_routing: dict[str, str] = field(default_factory=lambda: {"plan": "claude", "write": "claude", "fast": "claude"})
    local_base_url: str = "http://127.0.0.1:11434/v1"  # any OpenAI-compatible server: Ollama, LM Studio, llama.cpp, MLX
    local_api_key_env: str = ""
    local_models: dict[str, str] = field(default_factory=dict)  # model kind -> local model name
    local_vision: bool = False  # the local write model accepts images (step 7 screenshots)
    local_timeout: int = 900  # seconds the server may go silent (replies stream, so a slow but steady reply is fine)
    local_thinking: bool = False  # let reasoning models (Qwen3) think first: much slower, rarely better JSON here

    def is_web_app(self, app: str) -> bool:
        """A web app with its own repo (the admin panel): tested by URL only, never with an APK or iOS build."""
        a = self.apps.get(app)
        return bool(a and a.kind == "web")

    def for_app(self, app: str) -> "Settings":
        """The settings a job of this app works with. A web app has its own repo, suite, branch base and login; the
        Sharpsell app (common, standalone, both) uses these settings as they are."""
        if not self.is_web_app(app):
            return self
        a = self.apps[app]
        return replace(self, app_repo_path=a.repo_path or self.app_repo_path, flows_code_path=a.code_path,
                       git_base_branch=a.base_branch, login_env=a.login_env, starter_suite=STARTER_SUITE)

    @property
    def maestro_dir(self) -> Path:
        return self.app_repo_path / self.maestro_suite

    @property
    def suite_source(self) -> Path:
        """Where a draft suite is copied from: the repo's suite, else the starter suite (web apps only)."""
        if self.starter_suite and not (self.maestro_dir / "config.yaml").is_file():
            return self.starter_suite
        return self.maestro_dir

    def flow_env(self) -> dict[str, str]:
        """The variables passed to flows with -e (the ones that are set)."""
        values = {n: os.environ.get(self.login_env.get(n, n)) for n in self.maestro_pass_env}
        return {n: v for n, v in values.items() if v}

    def missing_login(self) -> list[str]:
        """This app's own login variables that aren't set in .env or the shell."""
        return [v for v in self.login_env.values() if not os.environ.get(v)]

    @property
    def db_path(self) -> Path:
        """sentinel.db; a data folder from before the rename keeps its testpilot.db."""
        old = self.data_dir / "testpilot.db"
        return old if old.exists() else self.data_dir / "sentinel.db"

    def job_dir(self, job_id: str) -> Path:
        d = self.data_dir / "jobs" / job_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def anthropic_api_key(self) -> str | None:
        return os.environ.get(self.anthropic_api_key_env) or None

    @property
    def figma_token(self) -> str | None:
        return os.environ.get(self.figma_token_env) or None

    @property
    def local_api_key(self) -> str | None:
        return os.environ.get(self.local_api_key_env) if self.local_api_key_env else None

    @property
    def notion_token(self) -> str | None:
        return os.environ.get(self.notion_token_env) or None


def _resolve(p: str, base: Path) -> Path:
    path = Path(os.path.expanduser(p))
    return path if path.is_absolute() else (base / path).resolve()


@lru_cache
def get_settings() -> Settings:
    explicit = env("CONFIG")
    candidates = [Path(explicit)] if explicit else [REPO_ROOT / "config.toml", REPO_ROOT / "config.example.toml"]
    cfg_path = next((p for p in candidates if p.exists()), None)
    raw = tomllib.loads(cfg_path.read_text()) if cfg_path else {}
    base = cfg_path.parent if cfg_path else REPO_ROOT

    data_dir = _resolve(env("DATA_DIR") or raw.get("data_dir", "data"), base)
    data_dir.mkdir(parents=True, exist_ok=True)

    apps = {
        key: AppTarget(
            key=key,
            label=a.get("label", key),
            path=a.get("path", ""),
            environments=list(a.get("environments", [])),
            ids=list(a.get("ids", [])),
            run_app_ids=dict(a.get("run_app_ids", {})),
            kind=str(a.get("kind", "mobile")),
            repo_path=_resolve(a["repo_path"], base) if a.get("repo_path") else None,
            code_path=str(a.get("code_path", "")),
            base_branch=str(a.get("base_branch", "")),
            login_env={str(k): str(v) for k, v in a.get("login_env", {}).items()},
        )
        for key, a in raw.get("apps", {}).items()
    }
    return Settings(
        port=int(raw.get("port", 7777)),
        app_repo_path=_resolve(raw.get("app_repo_path", "../sharp-sell"), base),
        data_dir=data_dir,
        anthropic_api_key_env=raw.get("anthropic_api_key_env", "ANTHROPIC_API_KEY"),
        figma_token_env=raw.get("figma_token_env", "FIGMA_TOKEN"),
        notion_token_env=raw.get("notion_token_env", "NOTION_TOKEN"),
        models={"plan": "claude-opus-5-5", "write": "claude-sonnet-5-5", "fast": "claude-haiku-5-5", **raw.get("models", {})},
        apps=apps,
        maestro_version=str(raw.get("maestro", {}).get("version", "")),
        maestro_suite=raw.get("maestro", {}).get("suite_dir", "Maestro"),
        maestro_pass_env=list(raw.get("maestro", {}).get("pass_env", ["LOGIN_EMAIL", "LOGIN_OTP"])),
        maestro_web_screen_size=str(raw.get("maestro", {}).get("web_screen_size", "1440x900")),
        auto_boot=bool(raw.get("maestro", {}).get("auto_boot", True)),
        keep_awake=bool(raw.get("maestro", {}).get("keep_awake", True)),
        live_screen=bool(raw.get("maestro", {}).get("live_screen", True)),
        git_base_branch=raw.get("maestro", {}).get("base_branch", ""),
        flows_code_path=str(raw.get("flows", {}).get("code_path", "")),
        flows_priorities=list(raw.get("flows", {}).get("priorities", ["P0"])),
        flows_max_cases=int(raw.get("flows", {}).get("max_cases", 0)),
        flows_tries=int(raw.get("flows", {}).get("tries", 5)),
        flows_passes=int(raw.get("flows", {}).get("passes", 2)),
        flows_review=bool(raw.get("flows", {}).get("review", True)),
        ai_routing={"plan": "claude", "write": "claude", "fast": "claude",
                    **{k: str(v).strip().lower() for k, v in raw.get("ai", {}).items() if k in ("plan", "write", "fast")}},
        local_base_url=str(raw.get("local", {}).get("base_url", "http://127.0.0.1:11434/v1")).rstrip("/"),
        local_api_key_env=str(raw.get("local", {}).get("api_key_env", "")),
        local_models={"plan": "qwen3:30b", "write": "qwen3-coder:30b", "fast": "qwen3:30b",
                      **{k: str(v) for k, v in raw.get("local", {}).get("models", {}).items()}},
        local_vision=bool(raw.get("local", {}).get("vision", False)),
        local_timeout=int(raw.get("local", {}).get("timeout", 900)),
        local_thinking=bool(raw.get("local", {}).get("thinking", False)),
    )
