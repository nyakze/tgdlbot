# The telegram bot token
token: str = "123456789:ABcdefGhiJKlmnO"

# Default bot language for users without an explicit choice: "ru" (default)
# or "en". English is opt-in: users switch with /lang, and the Telegram client
# language is never used for inference.
language: str = "ru"

# Telegram user id of the bot admin: receives access requests, manages the
# allowlist and uploads global cookies. Find yours by writing /start to
# @userinfobot or by checking data/access.log after the first /start.
admin_id: int | None = None

# Base URL of an optional local Telegram Bot API server (raises the upload
# limit from 50MB to 2GB). Leave None to use the official api.telegram.org,
# or enable the bundled "local-api" compose profile (see README) and set
# "http://telegram-bot-api:8081".
api_base_url: str | None = None

# A list of user ids that are allowed to use the bot, if None everyone is allowed
# (the access_requests flow is the primary allowlist mechanism, this is a
# secondary static filter)
whitelist: list[int] | None = None  # Example: [123456789, 987654321]

# A list of user ids that are not allowed to use the bot, if None everyone is allowed
blacklist: list[int] | None = None

# The logs channel id, if none set to None
logs: int | None = None

# The maximum file size in bytes. The official Bot API allows 50MB; with the
# local Bot API server (api_base_url set, "local-api" profile) Telegram
# accepts up to 2GB, so 2000000000 works there.
max_filesize: int = 50000000

# The maximum cookie file size in bytes (default 1MB)
max_cookie_filesize: int = 1000000

# Maximum number of concurrent downloads allowed per user
max_user_concurrent_downloads: int = 1

# Maximum number of concurrent downloads allowed globally (shared across all users).
# Keep at 1 on small VPS instances (1GB RAM).
max_global_concurrent_downloads: int = 1

# How many times to retry a download on transient errors (rate limiting, network timeouts)
max_retries: int = 3

# Seconds to wait between retry attempts
retry_delay: int = 5

# The output folder for downloaded files, it gets cleared after each download
output_folder: str = "/tmp/tg-dl"

# The allowed domains for downloading videos (subdomains are matched automatically).
# Code-level direct-media hosts from settings.BUILTIN_ALLOWED_DOMAINS are merged
# with this list (they need no extractor, only an allowlist entry).
allowed_domains: list[str] = [
    "youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "tiktok.com",
    "tt.site",
    "instagram.com",
    "twitter.com",
    "x.com",
    "threads.net",
    "threads.com",
    "pinterest.com",
    "pin.it",
    "vk.com",
    "vkvideo.ru",
    "vk.ru",
    "bsky.app",
    "facebook.com",
    "fb.watch",
    "fb.com",
    "twitch.tv",
    "reddit.com",
    "redd.it",
    "v.redd.it",
    "vimeo.com",
    "dailymotion.com",
    "dai.ly",
    "ok.ru",
    "odnoklassniki.ru",
    "rutube.ru",
    "soundcloud.com",
    "streamable.com",
    "mail.ru",
    "bandcamp.com",
    "mixcloud.com",
    "audiomack.com",
    "hearthis.at",
    "music.yandex.ru",
    "disk.yandex.ru",
    "disk.yandex.com",
    "pixiv.net",
]

# The allowed domains for downloading images via gallery-dl.
# If None, all domains are allowed.
allowed_image_domains: list[str] | None = None

# Test URLs used to check that stored cookies are still alive (yt-dlp metadata
# probe, no download). Platforms without a URL here are skipped by the cookie
# watchdog. The YouTube URL is the first video ever uploaded — always available.
cookie_test_urls: dict[str, str] = {
    "youtube": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
}

# How often (seconds) the background watchdog re-checks stored cookies and
# notifies the admin when they expired. It is also the housekeeping tick
# (tunnel/cache cleanup), and every configured test URL costs a request from
# that account — keep it gentle with burner accounts (1 day).
cookie_check_interval: int = 86400

# --- guest mode / inline mode (HTTPS tunnel) ---
# Public HTTPS base URL where downloaded files are published temporarily so
# guest/inline query results can carry them (your TLS gateway/reverse proxy
# terminates TLS in front of the bot's internal file server). Example:
# "https://example.org:8443". Set to None to disable guest/inline downloads.
tunnel_base_url: str | None = None

# Where published files live (defaults to <output_folder>/tunnel)
tunnel_dir: str | None = None

# Internal port of the tunnel file server (your reverse proxy forwards to it)
tunnel_port: int = 8090

# How long (seconds) a published file stays available before cleanup
tunnel_ttl: int = 86400

# Budget (seconds) to download before falling back to a deep-link card
# (guest queries expire ~4-5 minutes after the mention)
guest_deadline: int = 180

# Estimated size limit (bytes) for guest/inline downloads; larger files fall
# back to delivery in the bot's private chat
guest_maxsize: int = 400000000

# Skip the H.264 compatibility transcode for files bigger than this (bytes):
# transcoding needs CPU/RAM the small VPS doesn't have (and holds it for the
# whole encode). Oversized files are delivered as-is (some devices may not
# play their codec).
transcode_maxsize: int = 200000000

# Default video resolution cap (height in pixels): downloads prefer formats
# at or below this. Users can override per-person with the hidden /quality
# command in the bot (not listed in the command menu).
max_height: int = 720

# Yandex Music downloads use the official API, which needs an OAuth token.
# Link an account with the /yamusic command in the bot (device flow), or put
# an existing token here. The client id/secret are the public Yandex Music
# app credentials used by the device flow (same as yandex-music-api).
yandex_oauth_token: str | None = None
yandex_oauth_client_id: str = "23cabbbdc6cd418abb4b39c32c41195d"
yandex_oauth_client_secret: str = "53bc75238f0c4d08a118e51fe9203300"

# How long (seconds) delivered files stay reusable for instant cached
# re-delivery via Telegram file_id (no re-download). Public tunnel URLs
# expire earlier, with tunnel_ttl above.
cache_ttl: int = 2592000

# Enable the guest-mode and inline-query handlers (also requires toggles in
# BotFather: Guest Mode and Inline Mode). Inline is off by default — enable it
# together with the BotFather toggle once guest mode is confirmed working.
guest_enabled: bool = True
inline_enabled: bool = False

# Automatically DM the /stats report to the admin: "off", "1d" (daily),
# "7d" (weekly) or "30d" (monthly). The report covers the same period.
stats_report_interval: str = "off"

# bgutil PO token provider for YouTube (mints proof-of-origin tokens that
# survive YouTube's bot checks from datacenter IPs). URL of the
# bgutil-provider service; set to None to disable.
pot_provider_url: str | None = "http://bgutil-provider:4416"

# TLS impersonation target for curl-cffi (makes yt-dlp requests look like a
# real browser — critical for YouTube's bot checks). Set to None to disable.
impersonate: str | None = "chrome"

# Download retry chain for YouTube bot-checks ("Sign in to confirm...").
# Order: direct → one random relay from relay_proxy_urls → fallback_proxy_url.
# Each entry is a SOCKS5 proxy URL. The optional wg-relay-* / wg-proxy compose
# services (profile "wg") provide WireGuard-backed SOCKS5 exits; uncomment the
# examples below after enabling that profile. Leave empty / None to disable.
relay_proxy_urls: list[str] = []
# relay_proxy_urls = [
#     "socks5h://wg-relay-1:1080",
#     "socks5h://wg-relay-2:1080",
# ]
fallback_proxy_url: str | None = None
# fallback_proxy_url = "socks5h://wg-proxy:1080"

# Where to write the human-readable access log (id, username, first/last name,
# actions). Defaults to <data_dir>/access.log
access_log_path: str | None = None

# secret key used to encrypt/decrypt stored cookies
secret_key: str = "your-secret-key"

# this is used to solve youtube challenges, you can set it to None if you don't
# need it or change the runtime like {"bun": {"path": "bun"}}
js_runtime: dict[str, dict[str, str] | None] | None = {"node": {"path": "node"}}

# Channel to forward videos to when using the /forward command or when
# authorized users send links in private chat. Set to None to disable.
forward_to: int | None = None

# User IDs allowed to forward videos (used when forward_to is set)
forward_permissions: list[int] = []
