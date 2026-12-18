"""Configuration loaded once at startup from config.py (or built-in defaults).

Single source of truth for every tunable: all other modules import their
values from here. Restart the bot after editing config.py.
"""

import os

import config


whitelist = getattr(config, "whitelist", None)
blacklist = getattr(config, "blacklist", None)
logs = getattr(config, "logs", None)
js_runtime = getattr(config, "js_runtime", None)
max_filesize = getattr(config, "max_filesize", 50000000)
max_cookie_filesize = getattr(config, "max_cookie_filesize", 1000000)
max_user_concurrent_downloads = getattr(config, "max_user_concurrent_downloads", 1)
max_global_concurrent_downloads = getattr(config, "max_global_concurrent_downloads", 2)
max_retries = getattr(config, "max_retries", 3)
retry_delay = getattr(config, "retry_delay", 5)
# Direct-file hosts have no extractor, so they only need an allowlist entry.
# Kept here (in addition to config.allowed_domains) so a normal code deploy can
# enable one without editing the mounted, gitignored config.py on the server.
# jpg.wtf serves bare media files (https://www.jpg.wtf/<token>.mp4) — yt-dlp's
# generic extractor downloads them as-is.
BUILTIN_ALLOWED_DOMAINS = ("home.bygaga.ru", "jpg.wtf")
# Image-only services (gallery-dl, no yt-dlp extractor) reachable through the
# embed-fixer aliases (phixiv.net -> pixiv.net). Same idea: code-level, so a
# deploy works without a config.py edit.
BUILTIN_IMAGE_SITES = ("pixiv.net",)
allowed_domains = list(
    dict.fromkeys(
        [
            *getattr(config, "allowed_domains", []),
            *BUILTIN_IMAGE_SITES,
            *BUILTIN_ALLOWED_DOMAINS,
        ]
    )
)
forward_to: int | None = getattr(config, "forward_to", None)
forward_permissions: list[int] = getattr(config, "forward_permissions", [])
admin_id: int | None = getattr(config, "admin_id", None)
api_base_url: str | None = getattr(config, "api_base_url", None)
cookie_test_urls: dict[str, str] = getattr(config, "cookie_test_urls", {})
cookie_check_interval: int = getattr(config, "cookie_check_interval", 86400)
tunnel_base_url: str | None = getattr(config, "tunnel_base_url", None)
tunnel_dir: str | None = getattr(config, "tunnel_dir", None)
tunnel_port: int = getattr(config, "tunnel_port", 8090)
tunnel_ttl: int = getattr(config, "tunnel_ttl", 86400)
guest_deadline: int = getattr(config, "guest_deadline", 180)
guest_maxsize: int = getattr(config, "guest_maxsize", 400000000)
guest_enabled: bool = getattr(config, "guest_enabled", True)
inline_enabled: bool = getattr(config, "inline_enabled", False)
stats_report_interval: str = getattr(config, "stats_report_interval", "off")
transcode_maxsize: int = getattr(config, "transcode_maxsize", 200_000_000)
max_height_default: int = getattr(config, "max_height", 720)
pot_provider_url: str | None = getattr(
    config, "pot_provider_url", "http://bgutil-provider:4416"
)
impersonate_target: str | None = getattr(config, "impersonate", "chrome")
fallback_proxy_url: str | None = getattr(
    config, "fallback_proxy_url", "socks5h://wg-proxy:1080"
)
relay_proxy_urls: list[str] = getattr(config, "relay_proxy_urls", [])
# How long delivered file_ids stay reusable for instant cached re-delivery
# (30 days — Telegram file_ids live far longer than the public tunnel URLs).
cache_ttl: int = getattr(config, "cache_ttl", 2592000)
yandex_oauth_token: str | None = getattr(config, "yandex_oauth_token", None)
yandex_oauth_client_id: str = getattr(
    config, "yandex_oauth_client_id", "23cabbbdc6cd418abb4b39c32c41195d"
)
yandex_oauth_client_secret: str = getattr(
    config, "yandex_oauth_client_secret", "53bc75238f0c4d08a118e51fe9203300"
)

if max_user_concurrent_downloads < 1:
    max_user_concurrent_downloads = 1
if max_global_concurrent_downloads < 1:
    max_global_concurrent_downloads = 1

os.makedirs(config.output_folder, exist_ok=True)


script_dir = os.path.dirname(os.path.abspath(__file__))
data_dir = os.environ.get("DATA_DIR") or getattr(config, "data_dir", None)
if data_dir:
    os.makedirs(data_dir, exist_ok=True)
    db_path = os.path.join(data_dir, "db.db")
    legacy_db = os.path.join(script_dir, "db.db")
    if (
        os.path.isfile(legacy_db)
        and not os.path.exists(db_path)
        and os.path.abspath(legacy_db) != os.path.abspath(db_path)
    ):
        import shutil

        shutil.copy2(legacy_db, db_path)
else:
    db_path = os.path.join(script_dir, "db.db")

access_log_path = getattr(config, "access_log_path", None) or os.path.join(
    data_dir or script_dir, "access.log"
)

