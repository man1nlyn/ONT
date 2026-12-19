"""Configuration loading for the ONT bot.

Configuration is read from a simple .env file and/or process environment
variables. Process environment variables take precedence over the .env file.
No third-party dependency is required.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


class ConfigError(ValueError):
    """Raised when configuration is missing or invalid."""


def _parse_bool(value: str, default: bool) -> bool:
    if value is None:
        return default
    text = str(value).strip().lower()
    if text == "":
        return default
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    raise ConfigError(f"Invalid boolean value: {value!r}")


def _parse_int(value: str, default: int, name: str, minimum: int | None = None) -> int:
    if value is None or str(value).strip() == "":
        return default
    try:
        number = int(str(value).strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {value!r}") from exc
    if minimum is not None and number < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {number}")
    return number


def load_env_file(path: Path) -> dict[str, str]:
    """Parse a KEY=VALUE .env file. Missing files return an empty mapping."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line_no, raw_line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            raise ConfigError(f"{path}:{line_no}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise ConfigError(f"{path}:{line_no}: empty key")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = (
                    value.replace("\\n", "\n")
                    .replace("\\r", "\r")
                    .replace("\\t", "\t")
                    .replace('\\"', '"')
                    .replace("\\\\", "\\")
                )
        else:
            # Allow trailing comments on unquoted values.
            hash_pos = value.find(" #")
            if hash_pos >= 0:
                value = value[:hash_pos].rstrip()
        values[key] = value
    return values


@dataclass(frozen=True)
class Config:
    # Router
    host: str
    port: int
    scheme: str
    username: str
    password: str
    language: str = "english"
    timeout_seconds: int = 20
    ssl_verify: bool = True

    # Polling / state
    poll_interval_seconds: int = 20
    login_retry_seconds: int = 300
    max_backoff_seconds: int = 300
    failure_alert_threshold: int = 3
    state_file: Path = Path("state/ont_bot_state.json")
    log_file: Path | None = Path("state/ont_bot.log")
    log_level: str = "INFO"

    # Detection
    wifi_only: bool = True
    online_only: bool = True
    alert_on_first_run: bool = False
    notify_on_ip_change: bool = False

    # Notification channels
    console_notify: bool = True
    windows_toast: bool = False
    notify_timeout_seconds: int = 10
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_api_base: str = "https://api.telegram.org"
    discord_webhook_url: str = ""
    ntfy_url: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    ntfy_token: str = ""
    webhook_url: str = ""
    webhook_secret: str = ""

    def public_summary(self) -> dict[str, object]:
        """Return non-secret configuration values suitable for logging."""
        channels = []
        if self.console_notify:
            channels.append("console")
        if self.windows_toast:
            channels.append("windows_toast")
        if self.telegram_bot_token and self.telegram_chat_id:
            channels.append("telegram")
        if self.discord_webhook_url:
            channels.append("discord")
        if self.ntfy_topic:
            channels.append("ntfy")
        if self.webhook_url:
            channels.append("webhook")
        return {
            "router": f"{self.scheme}://{self.host}:{self.port}",
            "poll_interval_seconds": self.poll_interval_seconds,
            "login_retry_seconds": self.login_retry_seconds,
            "max_backoff_seconds": self.max_backoff_seconds,
            "failure_alert_threshold": self.failure_alert_threshold,
            "wifi_only": self.wifi_only,
            "online_only": self.online_only,
            "alert_on_first_run": self.alert_on_first_run,
            "notify_on_ip_change": self.notify_on_ip_change,
            "state_file": str(self.state_file),
            "log_file": str(self.log_file) if self.log_file else None,
            "channels": channels,
        }


def _resolve_path(base_dir: Path, value: str) -> Path | None:
    text = str(value).strip()
    if not text:
        return None
    p = Path(text).expanduser()
    if not p.is_absolute():
        p = base_dir / p
    return p


def load_config(
    env_file: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Config:
    """Load configuration from .env and process environment.

    Args:
        env_file: Path to .env. If None, uses <repo>/.env.
        environ: Optional mapping for testing; defaults to os.environ.
    """
    default_env = Path(__file__).resolve().parent.parent / ".env"
    env_path = Path(env_file).expanduser() if env_file is not None else default_env
    if not env_path.is_absolute():
        env_path = Path.cwd() / env_path
    env_path = env_path.resolve()

    file_values = load_env_file(env_path)
    proc_values = dict(os.environ if environ is None else environ)
    values: dict[str, str] = {**file_values, **proc_values}
    base_dir = env_path.parent if env_path.exists() else Path.cwd()

    def get(name: str, default: str = "") -> str:
        value = values.get(name)
        return default if value is None else str(value).strip()

    host = get("ONT_HOST", "192.168.100.1")
    port = _parse_int(get("ONT_PORT", "80"), 80, "ONT_PORT", minimum=1)
    scheme = get("ONT_SCHEME", "http").lower()
    if scheme not in {"http", "https"}:
        raise ConfigError("ONT_SCHEME must be 'http' or 'https'")
    username = get("ONT_USERNAME", "")
    password = get("ONT_PASSWORD", "")
    if not host:
        raise ConfigError("ONT_HOST is required")
    if not username:
        raise ConfigError("ONT_USERNAME is required (set it in .env or environment)")
    if not password:
        raise ConfigError("ONT_PASSWORD is required (set it in .env or environment)")

    poll_interval = _parse_int(
        get("POLL_INTERVAL_SECONDS", "20"), 20, "POLL_INTERVAL_SECONDS", minimum=2
    )
    login_retry = _parse_int(
        get("LOGIN_RETRY_SECONDS", "300"), 300, "LOGIN_RETRY_SECONDS", minimum=2
    )
    max_backoff = _parse_int(
        get("MAX_BACKOFF_SECONDS", "300"), 300, "MAX_BACKOFF_SECONDS", minimum=2
    )
    if max_backoff < poll_interval:
        raise ConfigError(
            f"MAX_BACKOFF_SECONDS ({max_backoff}) must be >= "
            f"POLL_INTERVAL_SECONDS ({poll_interval})"
        )
    failure_alert_threshold = _parse_int(
        get("FAILURE_ALERT_THRESHOLD", "3"), 3, "FAILURE_ALERT_THRESHOLD", minimum=1
    )
    timeout = _parse_int(get("ONT_TIMEOUT_SECONDS", "20"), 20, "ONT_TIMEOUT_SECONDS", minimum=1)
    ssl_verify = _parse_bool(get("ONT_SSL_VERIFY", "true"), True)
    wifi_only = _parse_bool(get("WIFI_ONLY", "true"), True)
    online_only = _parse_bool(get("ONLINE_ONLY", "true"), True)
    alert_on_first = _parse_bool(get("ALERT_ON_FIRST_RUN", "false"), False)
    notify_ip_change = _parse_bool(get("NOTIFY_ON_IP_CHANGE", "false"), False)
    log_level = get("LOG_LEVEL", "INFO").upper() or "INFO"

    state_file = _resolve_path(base_dir, get("STATE_FILE", "state/ont_bot_state.json")) or (
        base_dir / "state/ont_bot_state.json"
    )
    log_file = _resolve_path(base_dir, get("LOG_FILE", "state/ont_bot.log"))

    telegram_token = get("TELEGRAM_BOT_TOKEN")
    telegram_chat = get("TELEGRAM_CHAT_ID")
    if bool(telegram_token) != bool(telegram_chat):
        raise ConfigError(
            "Set both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (or leave both empty)"
        )
    ntfy_token = get("NTFY_TOKEN")
    ntfy_topic = get("NTFY_TOPIC")
    if ntfy_token and not ntfy_topic:
        raise ConfigError("NTFY_TOKEN is set but NTFY_TOPIC is empty")
    console_notify = _parse_bool(get("CONSOLE_NOTIFY", "true"), True)
    windows_toast = _parse_bool(get("WINDOWS_TOAST", "false"), False)
    notify_timeout = _parse_int(
        get("NOTIFY_TIMEOUT_SECONDS", "10"), 10, "NOTIFY_TIMEOUT_SECONDS", minimum=1
    )
    channels_enabled = any(
        [
            console_notify,
            windows_toast,
            telegram_token and telegram_chat,
            get("DISCORD_WEBHOOK_URL"),
            ntfy_topic,
            get("WEBHOOK_URL"),
        ]
    )
    if not channels_enabled:
        raise ConfigError(
            "No notification channel enabled. Enable CONSOLE_NOTIFY or configure "
            "Telegram, Discord, ntfy, webhook, or WINDOWS_TOAST."
        )

    return Config(
        host=host,
        port=port,
        scheme=scheme,
        username=username,
        password=password,
        language=get("ONT_LANGUAGE", "english") or "english",
        timeout_seconds=timeout,
        ssl_verify=ssl_verify,
        poll_interval_seconds=poll_interval,
        login_retry_seconds=login_retry,
        max_backoff_seconds=max_backoff,
        failure_alert_threshold=failure_alert_threshold,
        state_file=state_file,
        log_file=log_file,
        log_level=log_level,
        wifi_only=wifi_only,
        online_only=online_only,
        alert_on_first_run=alert_on_first,
        notify_on_ip_change=notify_ip_change,
        console_notify=console_notify,
        windows_toast=windows_toast,
        notify_timeout_seconds=notify_timeout,
        telegram_bot_token=telegram_token,
        telegram_chat_id=telegram_chat,
        telegram_api_base=get("TELEGRAM_API_BASE", "https://api.telegram.org")
        or "https://api.telegram.org",
        discord_webhook_url=get("DISCORD_WEBHOOK_URL"),
        ntfy_url=get("NTFY_URL", "https://ntfy.sh") or "https://ntfy.sh",
        ntfy_topic=ntfy_topic,
        ntfy_token=ntfy_token,
        webhook_url=get("WEBHOOK_URL"),
        webhook_secret=get("WEBHOOK_SECRET"),
    )
