import datetime
import functools
import json
import secrets
from html import escape
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from queue import PriorityQueue
from typing import Any, Callable
from urllib.parse import unquote, urlparse

import requests
import telebot
import yt_dlp
from telebot import apihelper, types
from telebot.util import quick_markup
from yt_dlp.utils import DownloadCancelled, DownloadError, ExtractorError

import config
from formatting import _fmt_bytes, _fmt_eta
from media import (
    AUDIO_EXTS,
    _build_ydl_opts,
    _cookie_for,
    _cookie_copy,
    _fetch_media_files,
    _download_threads_items,
    _fetch_threads_carousel,
    _fetch_threads_graphql_media,
    _fetch_threads_images,
    _threads_cookie_header,
    _threads_quote_unavailable_at,
    _fetch_vk_audio_playlist,
    _fetch_yamusic_album,
    _fetch_yamusic_playlist,
    _fetch_yamusic_track,
    _ig_carousel_files,
    _ig_app_probe,
    _is_ig_cookie_probe_error,
    _probe_audio_meta,
    _ig_share_url,
    _ig_story_url,
    _is_auth_error,
    _is_no_video_error,
    _is_text_only_post_error,
    _is_partial_download,
    _is_transient_error,
    _moon_bar,
    _proxy_chain,
    _remux_faststart,
    _route_name,
    _select_format,
    _use_ig_app_api,
    _use_ig_web_api,
    _user_max_height,
    _video_send_params,
    _ydl_net_opts,
    looks_like_audio,
    validate_instagram_cookies,
    validate_instagram_platform,
    vk_audio_playlist_id,
    yamusic_album_id,
    yamusic_non_track,
    yamusic_playlist_id,
    yamusic_track_id,
)
from settings import (
    BUILTIN_ALLOWED_DOMAINS,
    admin_id,
    allowed_domains,
    api_base_url,
    blacklist,
    cache_ttl,
    cookie_check_interval,
    cookie_test_urls,
    data_dir,
    fallback_proxy_url,
    forward_permissions,
    forward_to,
    guest_deadline,
    guest_enabled,
    guest_maxsize,
    inline_enabled,
    js_runtime,
    logs,
    max_cookie_filesize,
    max_filesize,
    max_global_concurrent_downloads,
    max_retries,
    max_user_concurrent_downloads,
    retry_delay,
    tunnel_base_url,
    tunnel_dir,
    tunnel_port,
    tunnel_ttl,
    whitelist,
    yandex_oauth_client_id,
    yandex_oauth_client_secret,
)
from stats import (
    STATS_REPORT_PERIODS,
    _build_stats_report,
    _report_interval,
    log_event,
)
from status import StatusTracker
from storage import (
    AUTH_COOKIE_NAMES,
    PLATFORM_DOMAINS,
    _cache_key,
    _cache_kind,
    _cache_store,
    _cookie_names,
    access_log,
    cache_drop,
    cache_store_audio,
    cache_touch,
    canonical_url,
    cookie_set_count,
    db_query,
    decrypt_cookie,
    delete_global_cookies,
    encrypt_cookie,
    ensure_access_user,
    filter_cookies_by_domain,
    get_access_status,
    get_global_cookie_file,
    global_cookie_platforms,
    global_cookie_summary,
    group_cookies_by_platform,
    init_db,
    platform_for_url,
    save_global_cookies,
    user_tag,
)
from strings import STRINGS, default_lang, set_current_lang, t
from tunnel import FileTunnel, start_server as start_tunnel_server






init_db()




# ---------------------------------------------------------------------------
# Access control, request logging and global cookie management (local additions)
# ---------------------------------------------------------------------------













_lang_cache: dict[int, str] = {}


def get_user_lang(user) -> str:
    """Resolve a user's language: saved /lang choice → config default.

    English is strictly opt-in: the Telegram client language is not used, and
    the default is never persisted — a default switch applies to everyone who
    has not made an explicit choice (see `reset_languages_to_default`).
    """
    if not user:
        return default_lang()
    if user.id in _lang_cache:
        return _lang_cache[user.id]
    row = db_query(
        "SELECT language FROM access_users WHERE user_id = ?", (user.id,), fetchone=True
    )
    lang = row[0] if row and row[0] in STRINGS else default_lang()
    _lang_cache[user.id] = lang
    return lang


def _lang_of(user_id: int) -> str:
    """Language of a user known only by id (e.g. notification targets)."""
    if user_id in _lang_cache:
        return _lang_cache[user_id]
    row = db_query(
        "SELECT language FROM access_users WHERE user_id = ?", (user_id,), fetchone=True
    )
    lang = row[0] if row and row[0] else default_lang()
    if lang not in STRINGS:
        lang = default_lang()
    _lang_cache[user_id] = lang
    return lang


def set_lang(user) -> None:
    set_current_lang(get_user_lang(user))


_LANGUAGE_RESET_KEY = "language_reset_ru_v1"


def reset_languages_to_default() -> None:
    """One-off migration: drop stored languages so everyone gets the default.

    Older versions inferred the language from the Telegram client and stored
    it in `access_users.language`; explicit `/lang` choices share that column,
    so inferred and chosen values cannot be told apart. Russian is the default
    and English is opt-in now, so the reset is applied once (tracked in
    `bot_kv`). It only runs when the configured default is Russian — an
    English-default deployment must never wipe choices to hand everyone
    English.
    """
    if default_lang() != "ru":
        return
    row = db_query(
        "SELECT 1 FROM bot_kv WHERE key = ?", (_LANGUAGE_RESET_KEY,), fetchone=True
    )
    if row:
        return
    db_query("UPDATE access_users SET language = NULL", commit=True)
    db_query(
        "INSERT OR REPLACE INTO bot_kv (key, value) VALUES (?, '1')",
        (_LANGUAGE_RESET_KEY,),
        commit=True,
    )
    _lang_cache.clear()
    access_log("language reset: stored choices cleared for the Russian default")


def is_permitted(user) -> bool:
    if not user:
        return False
    if admin_id and user.id == admin_id:
        return True
    return get_access_status(user.id) == "allowed"


def notify_admin_access_request(user) -> None:
    if not admin_id:
        return
    admin_lang = _lang_of(admin_id)
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton(
            t("btn_grant", lang=admin_lang), callback_data=f"access:allow:{user.id}"
        ),
        types.InlineKeyboardButton(
            t("btn_ban", lang=admin_lang), callback_data=f"access:ban:{user.id}"
        ),
    )
    name = " ".join(p for p in [user.first_name, user.last_name] if p) or "-"
    username = f"@{escape(user.username)}" if user.username else "-"
    bot.send_message(
        admin_id,
        t(
            "access_request_notify",
            lang=admin_lang,
            user_id=user.id,
            username=username,
            name=escape(name),
            time=f"{datetime.datetime.now():%Y-%m-%d %H:%M}",
        ),
        parse_mode="HTML",
        reply_markup=markup,
    )
















def validate_platform_cookies(
    platform: str, manual: bool = False
) -> tuple[bool, str]:
    """Probe a known URL with the platform cookies to check the session is alive.

    `manual` is the on-demand `/checkcookies` path: Instagram has no fixed
    test URL (no periodic watchdog requests for the burner), but a manual
    check can use its current-user endpoint.
    """
    if manual and platform == "instagram":
        return validate_instagram_platform()
    url = cookie_test_urls.get(platform)
    if not url:
        return True, t("cookie_skip_no_test_url")
    tmp = os.path.join(config.output_folder, f"cookiecheck_{platform}.txt")
    try:
        if not get_global_cookie_file(platform, tmp):
            return True, t("cookie_skip_not_loaded")
        opts = {
            "cookiefile": tmp,
            "socket_timeout": 25,
            "quiet": True,
            "no_warnings": True,
        }
        if js_runtime is not None:
            opts["js_runtimes"] = js_runtime
            opts["remote_components"] = {"ejs:github"}
        opts.update(_ydl_net_opts())
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=False)
        return True, "ok"
    except Exception as e:
        return False, str(e)[:300]
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)




_cookie_alert_ts: dict[str, float] = {}
COOKIE_ALERT_COOLDOWN = 6 * 3600


def maybe_notify_cookie_issue(url: str, error: Exception) -> None:
    """Tell the admin when downloads fail because cookies expired."""
    if not admin_id or not _is_auth_error(error):
        return
    platform = platform_for_url(url) or "unknown"
    row = db_query(
        "SELECT 1 FROM cookie_pool WHERE platform = ?", (platform,), fetchone=True
    )
    if not row:
        return
    now = time.time()
    if now - _cookie_alert_ts.get(platform, 0) < COOKIE_ALERT_COOLDOWN:
        return
    _cookie_alert_ts[platform] = now
    access_log(f"cookie-expiry suspect platform={platform} err={str(error)[:150]}")
    bot.send_message(
        admin_id,
        t("cookie_expiry_suspect", lang=_lang_of(admin_id), platform=platform),
        parse_mode="HTML",
    )


def _cookie_watchdog() -> None:
    """Periodically probe stored cookies and alert the admin when they die."""
    while True:
        time.sleep(cookie_check_interval)
        try:
            if tunnel:
                tunnel.cleanup()
            cutoff = time.time() - max(cache_ttl, 3600)
            db_query(
                "DELETE FROM tunnel_cache WHERE created_at < ?", (cutoff,), commit=True
            )
            db_query(
                "DELETE FROM pending_guest WHERE created_at < ?", (cutoff,), commit=True
            )
            with _jobs_lock:
                for jid in [
                    jid
                    for jid, j in _query_jobs.items()
                    if time.time() - j.get("ts", 0) > 3600
                ]:
                    _query_jobs.pop(jid, None)
            platforms = global_cookie_platforms()
            for platform in platforms:
                ok, detail = validate_platform_cookies(platform)
                if ok:
                    if detail == "ok":
                        access_log(f"cookie-check {platform}: OK")
                    else:
                        access_log(f"cookie-check {platform}: skip ({detail})")
                else:
                    access_log(f"cookie-check {platform}: FAIL {detail}")
                    if admin_id:
                        bot.send_message(
                            admin_id,
                            t(
                                "cookie_watchdog_fail",
                                lang=_lang_of(admin_id),
                                platform=platform,
                                detail=escape(detail[:250]),
                            ),
                            parse_mode="HTML",
                        )
        except Exception as e:
            print(f"cookie watchdog error: {e}")

apihelper.CONNECT_TIMEOUT = 30
apihelper.READ_TIMEOUT = 600
if api_base_url:
    # Local Bot API server: raises the upload limit from 50MB to 2GB
    apihelper.API_URL = api_base_url.rstrip("/") + "/bot{0}/{1}"
    apihelper.FILE_URL = api_base_url.rstrip("/") + "/file/bot{0}/{1}"
bot = telebot.TeleBot(config.token)


def _tg_fetch_file(file_path: str) -> bytes:
    """Fetch a Telegram file.

    The local Bot API server in --local mode returns a filesystem path from
    getFile; the file then lives in the shared data volume and is read
    directly from disk. Otherwise download via the standard /file/ endpoint.
    """
    if file_path.startswith("/"):
        mapped = file_path.replace(
            "/var/lib/telegram-bot-api", "/app/data/bot-api", 1
        )
        for candidate in (mapped, file_path):
            if os.path.isfile(candidate):
                with open(candidate, "rb") as f:
                    return f.read()
        raise RuntimeError(f"local file not found: {mapped}")
    base = (api_base_url or "https://api.telegram.org").rstrip("/")
    resp = requests.get(f"{base}/file/bot{config.token}/{file_path}", timeout=120)
    if resp.status_code != 200:
        raise RuntimeError(f"file download failed: HTTP {resp.status_code}")
    return resp.content
last_edited = {}
awaiting_cookie_upload: dict[int, dict] = {}
# (priority, seq, task): 0 = small jobs first (audio, photos), then FIFO
download_queue: PriorityQueue = PriorityQueue()
queue_seq = 0
queue_lock = threading.Lock()
active_global_downloads = 0
active_user_downloads: dict[int, int] = {}
queued_user_downloads: dict[int, int] = {}
_format_registry: dict[str, str] = {}
_format_counter = 0
format_lock = threading.Lock()


# --- statistics -------------------------------------------------------------




# --- download scheduler -----------------------------------------------------
#
# One waiting line for every download path (PM, guest, inline). Small jobs
# (audio, photo posts) jump ahead of queued videos; a video never waits for
# another video if a slot is free. Running downloads are never paused —
# yt-dlp streams can't be resumed reliably.


class DownloadGate:
    """Shared slot pool: FIFO for equal priority, small jobs first."""

    def __init__(self, slots: int):
        self.slots = max(1, slots)
        self.cv = threading.Condition()
        self.active = 0
        self.waiting: list[dict] = []  # {small, seq, event, started}
        self._seq = 0
        self.durations: list[float] = []  # rolling window for ETA

    def _order(self) -> list[dict]:
        return sorted(self.waiting, key=lambda e: (not e["small"], e["seq"]))

    def _try_grant(self) -> None:
        while self.waiting and self.active < self.slots:
            entry = self._order()[0]
            self.waiting.remove(entry)
            self.active += 1
            entry["event"].set()

    def acquire(
        self,
        small: bool = False,
        on_wait=None,
        timeout: float | None = None,
    ):
        """Block until a slot opens. Returns a token for `release` (or None)."""
        with self.cv:
            self._seq += 1
            entry = {
                "small": small,
                "seq": self._seq,
                "event": threading.Event(),
                "started": time.time(),
            }
            self.waiting.append(entry)
            self._try_grant()
            while not entry["event"].is_set():
                if on_wait:
                    try:
                        on_wait(self._position(entry), self.eta())
                    except Exception:
                        pass
                if entry["event"].wait(timeout=15):
                    break
                if timeout is not None and time.time() - entry["started"] > timeout:
                    if entry in self.waiting:
                        self.waiting.remove(entry)
                    return None
        return entry

    def release(self, entry) -> None:
        if entry is None:
            return
        with self.cv:
            self.active = max(0, self.active - 1)
            self.durations.append(time.time() - entry["started"])
            self.durations = self.durations[-50:]
            self._try_grant()
            self.cv.notify_all()

    def _position(self, entry: dict) -> int:
        return self._order().index(entry) + 1

    def eta(self) -> float:
        """Rough per-job wait estimate, seconds."""
        if not self.durations:
            return 0.0
        return sum(self.durations) / len(self.durations)

    def status(self) -> dict:
        with self.cv:
            return {
                "active": self.active,
                "waiting": len(self.waiting),
                "slots": self.slots,
            }


# One slot beyond max_global_concurrent_downloads: even when all regular slots
# are taken by big videos, a new request gets a fair chance to run alongside.
gate = DownloadGate(slots=max_global_concurrent_downloads + 1)










def _is_light_job(audio: bool, image: bool) -> bool:
    """Small requests get priority in the queue: audio and photo posts."""
    return bool(audio or image)


# Services this bot can only download as images (no yt-dlp extractor). A
# plain link still goes through the image (gallery-dl) path automatically.
_IMAGE_ONLY_PLATFORMS = {"pixiv"}


def _is_photo_url(url: str) -> bool:
    return platform_for_url(url) in _IMAGE_ONLY_PLATFORMS






def youtube_url_validation(url):
    youtube_regex = (
        r"(https?://)?(www\.|m\.)?"
        r"(youtube|youtu|youtube-nocookie)\.(com|be)/"
        r"(watch\?v=|embed/|v/|.+\?v=)?([^&=%\?]{11})"
    )

    youtube_regex_match = re.match(youtube_regex, url)
    if youtube_regex_match:
        return youtube_regex_match

    return youtube_regex_match


def is_allowed_domain(url):
    """
    Check if URL belongs to one of the allowed domains (subdomains included).
    """

    try:
        parsed_url = urlparse(url)
        domain = parsed_url.netloc.lower()

        # Remove port if present
        if ":" in domain:
            domain = domain.split(":")[0]

        return any(
            domain == allowed or domain.endswith("." + allowed)
            for allowed in allowed_domains
        )
    except Exception:  # urlparse(None) raises TypeError, garbage raises ValueError
        return False


# Display names for the /sites list: several domains of one service collapse
# into one line. Domains missing here are shown as-is, so a newly allowlisted
# site still appears without code changes.
_SITE_LABELS = {
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "youtube-nocookie.com": "YouTube",
    "tiktok.com": "TikTok",
    "tt.site": "TikTok",
    "instagram.com": "Instagram",
    "twitter.com": "Twitter/X",
    "x.com": "Twitter/X",
    "threads.net": "Threads",
    "threads.com": "Threads",
    "pinterest.com": "Pinterest",
    "pin.it": "Pinterest",
    "vk.com": "VK / VK Video",
    "vkvideo.ru": "VK / VK Video",
    "vk.ru": "VK / VK Video",
    "bsky.app": "Bluesky",
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
    "fb.com": "Facebook",
    "twitch.tv": "Twitch",
    "reddit.com": "Reddit",
    "redd.it": "Reddit",
    "v.redd.it": "Reddit",
    "vimeo.com": "Vimeo",
    "dailymotion.com": "Dailymotion",
    "dai.ly": "Dailymotion",
    "ok.ru": "OK.ru",
    "odnoklassniki.ru": "OK.ru",
    "rutube.ru": "Rutube",
    "soundcloud.com": "SoundCloud",
    "streamable.com": "Streamable",
    "mail.ru": "Mail.ru",
    "bandcamp.com": "Bandcamp",
    "mixcloud.com": "Mixcloud",
    "audiomack.com": "Audiomack",
    "hearthis.at": "hearthis.at",
    "music.yandex.ru": "Yandex Music",
    "disk.yandex.ru": "Yandex Disk",
    "disk.yandex.com": "Yandex Disk",
    "pixiv.net": "Pixiv",
}
# Built-in direct-media hosts are plumbing (e.g. the home vault), not public
# services — keep them out of the user-facing list.
_HIDDEN_SITE_DOMAINS = set(BUILTIN_ALLOWED_DOMAINS)


def _listed_site_names(domains) -> list[str]:
    names: list[str] = []
    for domain in domains:
        if domain in _HIDDEN_SITE_DOMAINS:
            continue
        label = _SITE_LABELS.get(domain, domain)
        if label not in names:
            names.append(label)
    return names


def _supported_sites_text(lang: str | None = None) -> str:
    """Build the /sites message from the real allowlists in config."""
    names = _listed_site_names(allowed_domains)
    lines = [t("sites_title", lang=lang), ""]
    lines.extend(f"• {escape(name)}" for name in names)

    image_domains = getattr(config, "allowed_image_domains", None)
    if image_domains is None:
        lines.extend(["", t("sites_images_any", lang=lang)])
    else:
        image_names = _listed_site_names(image_domains)
        if image_names:
            lines.extend(
                [
                    "",
                    t(
                        "sites_images_list",
                        lang=lang,
                        sites=", ".join(escape(name) for name in image_names),
                    ),
                ]
            )

    lines.extend(["", t("sites_footer", lang=lang)])
    return "\n".join(lines)


# help texts are resolved at call time via t() so that per-user language works


@bot.message_handler(commands=["start"])
def start_command(message):
    user = message.from_user
    if not user:
        return

    status, is_new = ensure_access_user(user)
    access_log(f"/start | {user_tag(user)} | status={status}")

    parts = (message.text or "").split(maxsplit=1)
    payload = parts[1] if len(parts) > 1 else ""

    def _consume_guest_payload() -> bool:
        if not payload.startswith("g_"):
            return False
        row = db_query(
            "SELECT url FROM pending_guest WHERE key = ?",
            (payload[2:],),
            fetchone=True,
        )
        if not row:
            return False
        db_query("DELETE FROM pending_guest WHERE key = ?", (payload[2:],), commit=True)
        enqueue_download(message, row[0])
        return True

    if admin_id and user.id == admin_id:
        if _consume_guest_payload():
            return
        bot.reply_to(
            message,
            t("help_text") + t("admin_help_text"),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        return

    if status == "allowed":
        if _consume_guest_payload():
            return
        bot.reply_to(
            message, t("help_text"), parse_mode="HTML", disable_web_page_preview=True
        )
    elif status == "banned":
        bot.reply_to(message, t("start_banned"))
    else:
        notify_admin_access_request(user)
        if is_new:
            bot.reply_to(message, t("start_welcome_new"))
        else:
            bot.reply_to(message, t("start_welcome_again"))


@bot.message_handler(commands=["lang", "language"])
def lang_command(message):
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("English 🇬🇧", callback_data="lang:en"),
        types.InlineKeyboardButton("Русский 🇷🇺", callback_data="lang:ru"),
    )
    bot.reply_to(message, t("lang_choose"), reply_markup=markup)


def _blocked_private(message) -> bool:
    return (
        message.chat.type == "private"
        and message.from_user is not None
        and not is_permitted(message.from_user)
    )


@bot.message_handler(
    func=_blocked_private,
    content_types=[
        "text",
        "photo",
        "audio",
        "video",
        "document",
        "voice",
        "video_note",
        "sticker",
    ],
)
def blocked_user(message):
    user = message.from_user
    status = get_access_status(user.id) or "unknown"
    access_log(
        f"BLOCKED | {user_tag(user)} | status={status} | {(message.text or message.caption or '')[:80]}"
    )
    if status == "banned":
        bot.reply_to(message, t("start_banned"))
    else:
        bot.reply_to(message, t("no_access"))


@bot.message_handler(commands=["help"])
def help_command(message):
    text = t("help_text")
    if admin_id and message.from_user and message.from_user.id == admin_id:
        text += t("admin_help_text")
    bot.reply_to(message, text, parse_mode="HTML", disable_web_page_preview=True)


@bot.message_handler(commands=["sites"])
def sites_command(message):
    """List supported sites; in a group the list is sent to the user's DM."""
    user = message.from_user
    if not user:
        return
    lang = get_user_lang(user)
    text = _supported_sites_text(lang)
    if getattr(message.chat, "type", "private") == "private":
        bot.reply_to(message, text, parse_mode="HTML", disable_web_page_preview=True)
        return
    try:
        bot.send_message(
            user.id, text, parse_mode="HTML", disable_web_page_preview=True
        )
    except Exception as e:
        # e.g. the user never opened the bot: answer right where it was asked
        access_log(f"/sites DM failed | {user_tag(user)} | {e}")
        bot.reply_to(message, text, parse_mode="HTML", disable_web_page_preview=True)
        return
    bot.reply_to(message, t("sites_sent_dm", lang=lang))


def _validate_url(message, url: str, image: bool = False) -> bool:
    """Validate URL domain and YouTube-specific rules. Returns False and replies if invalid."""
    if image:
        allowed_img = getattr(config, "allowed_image_domains", None)
        if allowed_img is not None:
            try:
                parsed_url = urlparse(url)
                domain = parsed_url.netloc.lower()
                if ":" in domain:
                    domain = domain.split(":")[0]
                is_allowed = False
                for allowed_domain in allowed_img:
                    if domain == allowed_domain or domain.endswith("." + allowed_domain):
                        is_allowed = True
                        break
                if not is_allowed:
                    bot.reply_to(
                        message,
                        t("invalid_url_image_domain"),
                    )
                    return False
            except (ValueError, AttributeError):
                bot.reply_to(message, t("invalid_url"))
                return False
        return True

    if not is_allowed_domain(url):
        bot.reply_to(
            message,
            t("invalid_url_domains"),
        )
        return False

    if urlparse(url).netloc in {
        "www.youtube.com",
        "youtube.com",
        "youtu.be",
        "m.youtube.com",
        "youtube-nocookie.com",
    }:
        if not youtube_url_validation(url):
            bot.reply_to(message, t("invalid_url_youtube"))
            return False

    return True


def _pm_editor(message, msg, min_gap: float = 5.0):
    """Throttled edit of the PM status message (Telegram dislikes spam).

    `force=True` bypasses the throttle — for stage changes and heartbeats.
    """

    def _edit(text: str, force: bool = False) -> None:
        key = f"{message.chat.id}-{msg.message_id}"
        last = last_edited.get(key)
        if (
            not force
            and last
            and (datetime.datetime.now() - last).total_seconds() < min_gap
        ):
            return
        bot.edit_message_text(
            chat_id=message.chat.id,
            message_id=msg.message_id,
            text=text,
            parse_mode="HTML",
        )
        last_edited[key] = datetime.datetime.now()

    return _edit


# Minimum gap between non-essential status-card edits (progress flashes)
_INLINE_EDIT_GAP = 5.0


def _make_progress_hook(message, msg, tracker=None) -> Callable:
    """Return a yt-dlp progress hook that throttles Telegram edits to once per 5s.

    Progress is aggregated across download phases (video and audio are
    separate files); postprocessor events show the merge stage.
    """
    phases: dict[str, tuple[int, int]] = {}
    _edit = _pm_editor(message, msg)

    def progress(d):
        try:
            if d["status"] == "downloading":
                downloaded_bytes = d.get("downloaded_bytes", 0)
                if downloaded_bytes > max_filesize:
                    raise DownloadCancelled("File too large")

                fname = d.get("filename") or d.get("tmpfilename") or "part"
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                phases[fname] = (downloaded_bytes, total)
                done_all = sum(v[0] for v in phases.values())
                total_all = sum(v[1] for v in phases.values())
                if not total_all:
                    return
                perc = min(100, round(done_all * 100 / total_all))
                moon, bar = _moon_bar(perc)
                text = t(
                    "downloading_progress",
                    title=(d.get("info_dict") or {}).get("title") or "",
                    moon=moon,
                    bar=bar,
                    perc=perc,
                )
                if tracker is not None:
                    tracker.flash(text)
                else:
                    _edit(text)
            elif d["status"] == "started" and d.get("postprocessor"):
                text = escape(t("stage_merging"))
                if tracker is not None:
                    tracker.stage(text)
                else:
                    _edit(text, force=True)
        except DownloadCancelled:
            raise
        except Exception as e:
            print(e)

    return progress


class MissingInfoError(Exception):
    pass






# Post texts are shown as-is in captions, capped well below Telegram's
# 1024-char caption limit (the source link takes the rest)
_CAPTION_TEXT_LIMIT = 700


def _caption_text(title: str) -> str:
    """Post text for captions: trimmed, capped, ellipsized."""
    text = (title or "").strip()
    if len(text) > _CAPTION_TEXT_LIMIT:
        text = text[: _CAPTION_TEXT_LIMIT - 1].rstrip() + "…"
    return text


# Service logos from the public "UX post tools" custom-emoji pack
# (t.me/addemoji/uxtools). Each entry is (custom_emoji_id, fallback emoji).
# Threads/Facebook/SoundCloud etc. are absent from the pack — they keep the
# text-only `source` label.
_SOURCE_EMOJI: dict[str, tuple[str, str]] = {
    "youtube": ("5463206079913533096", "🎬"),
    "instagram": ("5463238270693416950", "📸"),
    "tiktok": ("5465416081105493315", "🎵"),
    "twitter": ("5465453979896913711", "🐦"),
    "vk": ("5463101531819613579", "💬"),
    "okru": ("5465607821330487387", "🌐"),
    "bsky": ("5465508547456409848", "🦋"),
    "twitch": ("5462978206128678144", "🎮"),
    "reddit": ("5465648490375814741", "👽"),
    "vimeo": ("5465408341574425347", "🎬"),
    "pinterest": ("5463065561468510637", "📌"),
    "yandex": ("5462896876627958549", "🎵"),
}

# Yandex Music has its own logo in the pack (yellow ring + red note); the
# `yandex` entry above is the global "Я" mark used for Disk and other services.
_YANDEX_MUSIC_EMOJI: tuple[str, str] = ("5462953286728425091", "🎵")


def _source_emoji(url: str) -> tuple[str, str] | None:
    """Custom emoji `(id, fallback)` for a known source, else None."""
    platform = platform_for_url(url)
    if platform == "yandex" and "music.yandex" in (url or "").lower():
        return _YANDEX_MUSIC_EMOJI
    return _SOURCE_EMOJI.get(platform or "")


def _source_label(url: str) -> str:
    """Caption link label: plain `source`; the service icon carries the brand."""
    return "source"


def _rich_title(url: str, title: str, emoji: str = "") -> list:
    """Caption parts for a rich media block: post text, then a source link.

    Rich messages take captions from the block's `caption` field (plain/RichText
    parts), NOT from the message-level html field — `InputRichMessage` accepts
    exactly one of html/markdown/blocks. Rich captions have no quote styling,
    so the text is a plain part and the short source label follows on its own
    line.
    """
    text = _caption_text(title)
    parts: list = []
    if text:
        parts.append(text + "\n\n")
    icon = _source_emoji(url)
    if icon:
        emoji_id, fallback = icon
        parts.append(
            types.RichTextCustomEmoji(
                custom_emoji_id=emoji_id,
                alternative_text=emoji or fallback,
            )
        )
        parts.append(" ")
    elif emoji:
        parts.append(f"{emoji} ")
    parts.append(types.RichTextUrl(text=_source_label(url), url=url))
    return parts


def _title_link(url: str, title: str, emoji: str = "") -> str:
    """Caption body: the post text as a quote, then the source link.

    The text is shown as-is in a <blockquote> (the closest Telegram has to a
    muted aside) and the link below says `source` next to the service icon —
    long post texts used to be cut into an unreadable link label instead.
    """
    label = escape(_source_label(url))
    icon = _source_emoji(url)
    if icon:
        emoji_id, fallback = icon
        prefix = (
            f'<tg-emoji emoji-id="{emoji_id}">{emoji or fallback}</tg-emoji>'
        )
    else:
        prefix = emoji
    link = f'{prefix} <a href="{escape(url, quote=True)}">{label}</a>'.strip()
    text = _caption_text(title)
    if not text:
        return link
    return f"<blockquote>{escape(text)}</blockquote>\n{link}"


def _get_downloaded_file(info: Any) -> dict:
    """Return the requested download entry, raising if the file wasn't saved."""

    downloads = info.get("requested_downloads") or None

    if not downloads:
        if info.get("entries") is not None and len(info.get("entries")) > 0:
            downloads = info.get("entries")[0].get("requested_downloads") or None

    if not downloads or len(downloads) == 0:
        raise MissingInfoError("No requested downloads found")

    filepath = downloads[0].get("filepath")
    if not filepath or not os.path.exists(filepath):
        # yt-dlp skips the download without raising when the file exceeds max_filesize
        raise DownloadCancelled("File too large")
    if os.path.getsize(filepath) > max_filesize:
        raise DownloadCancelled("File too large")

    # requested_downloads entries carry only file fields — captions and the
    # audio upload name need the top-level info values
    downloaded = downloads[0]
    for key in (
        "title", "artist", "creator", "uploader", "channel", "duration",
    ):
        if downloaded.get(key) is None and info.get(key) is not None:
            downloaded[key] = info[key]
    return downloaded


def _safe_filename(name: str, fallback: str = "") -> str:
    """A human-readable, filesystem-safe file name from a post title."""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:60].rstrip(" .") or fallback


def _audio_send_params(path: str, fallback: dict | None = None) -> dict:
    """duration/title/performer for send_audio / InputMediaAudio.

    The local Bot API's own probe writes duration 0 (the player shows 00:00
    until playback starts) and no tags — so the file name became the track
    title. Probe locally; file tags win over the fallback (post info).
    """
    meta = _probe_audio_meta(path)
    fb = fallback or {}
    params = {}
    duration = meta["duration"] or fb.get("duration")
    if duration:
        params["duration"] = int(round(float(duration)))
    title = (meta["title"] or str(fb.get("title") or "")).strip()
    if title:
        params["title"] = title[:64]
    performer = (meta["artist"] or str(fb.get("artist") or "")).strip()
    if performer:
        params["performer"] = performer[:64]
    return params


def _is_gif_video(download: dict) -> bool:
    """True for Twitter's GIF-as-MP4 media (`/tweet_video/...`)."""
    media_url = download.get("url") or ""
    return "/tweet_video/" in urlparse(media_url).path


def _should_send_gif(
    download: dict, audio: bool, forward: bool, force_gif: bool = False
) -> bool:
    """One-off `/gif` request: convert only actual GIF-as-MP4 sources."""
    return bool(force_gif and not audio and not forward and _is_gif_video(download))


def _convert_to_gif(path: str, title: str = "") -> str | None:
    """Turn a short silent MP4/GIF source into a real .gif file.

    Telegram's animations are MP4 under the hood (Save As gives .mp4); `/gif`
    is explicitly for getting a genuine GIF document instead. The palette
    pass keeps the size/quality sane; long clips are cut at 20 seconds and
    oversized results fall back to the video path.
    """
    if not path or not os.path.isfile(path):
        return None
    out = os.path.join(
        os.path.dirname(path), _safe_filename(title, "animation") + ".gif"
    )
    vf = (
        "fps=15,scale=480:-2:flags=lanczos,"
        "split[s0][s1];[s0]palettegen=max_colors=128[p];"
        "[s1][p]paletteuse=dither=bayer"
    )
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", path, "-an",
                "-t", "20", "-vf", vf, "-loop", "0", out,
            ],
            check=True,
            capture_output=True,
            timeout=180,
        )
    except Exception as e:
        access_log(f"gif conversion failed: {str(e)[:120]}")
        if os.path.exists(out):
            os.remove(out)
        return None
    if not os.path.isfile(out) or os.path.getsize(out) == 0:
        return None
    if os.path.getsize(out) > 50_000_000:
        access_log(f"gif too large: {_fmt_bytes(os.path.getsize(out))}")
        os.remove(out)
        return None
    return out


def _send_media(
    message, download: dict, audio: bool, forward: bool = False, url: str = "",
    on_stage=None, force_gif: bool = False,
) -> str | None:
    """Send the downloaded file back to the user. Returns its file_id."""

    # /audio output or an audio-only source (SoundCloud, Bandcamp, podcasts…)
    is_audio = audio or os.path.splitext(download["filepath"])[1].lower() in AUDIO_EXTS
    download["is_audio"] = is_audio
    if not is_audio:
        download["filepath"], download["transcoded"] = _remux_faststart(
            download["filepath"], on_stage
        )
    as_gif = _should_send_gif(download, is_audio, forward, force_gif)
    caption = _title_link(
        download.get("webpage_url") or url,
        download.get("title") or "",
        "🎞" if as_gif else ("🎵" if is_audio else "🎬"),
    )
    # audio: upload a copy named after the post — the file name is what a
    # player without tags shows; the temp names are tokens like "123_.mp3"
    audio_copy = ""
    if is_audio:
        ext = os.path.splitext(download["filepath"])[1].lower()
        nice = _safe_filename(download.get("title") or "")
        if nice:
            audio_copy = os.path.join(
                os.path.dirname(download["filepath"]), nice + ext
            )
            try:
                shutil.copyfile(download["filepath"], audio_copy)
            except OSError:
                audio_copy = ""
    send_path = audio_copy or download["filepath"]
    try:
        with open(send_path, "rb") as f:
            channel_id = message.chat.id
            if forward:
                assert forward_to is not None, (
                    "forward_to is required when forwarding videos"
                )
                channel_id = forward_to
            if as_gif:
                gif_path = _convert_to_gif(
                    download["filepath"], download.get("title") or ""
                )
                if gif_path:
                    try:
                        with open(gif_path, "rb") as gf:
                            sent = bot.send_document(
                                channel_id,
                                gf,
                                caption=caption,
                                parse_mode="HTML",
                                reply_to_message_id=message.message_id,
                                timeout=900,
                                visible_file_name=os.path.basename(gif_path),
                                disable_content_type_detection=True,
                            )
                        download["is_gif"] = True
                        return sent.document.file_id if sent.document else None
                    except Exception as e:
                        # keep the normal video path as a safe fallback
                        access_log(
                            f"gif document send failed, falling back to video: "
                            f"{str(e)[:120]}"
                        )
                    finally:
                        if os.path.exists(gif_path):
                            os.remove(gif_path)
            if is_audio:
                sent = bot.send_audio(
                    channel_id,
                    f,
                    caption=caption,
                    parse_mode="HTML",
                    reply_to_message_id=message.message_id,
                    timeout=900,
                    **_audio_send_params(download["filepath"], download),
                )
                return sent.audio.file_id if sent.audio else None
            else:
                sent = bot.send_video(
                    channel_id,
                    f,
                    caption=caption,
                    parse_mode="HTML",
                    timeout=900,
                    supports_streaming=True,
                    # probed locally: the API's own detection fails on bigger
                    # files and iOS then renders a square, unsavable video
                    **_video_send_params(download["filepath"], download),
                )
                return sent.video.file_id if sent.video else None
    finally:
        if audio_copy and os.path.exists(audio_copy):
            try:
                os.remove(audio_copy)
            except OSError:
                pass


def send_image_group(
    chat_id: int,
    filepaths: list[str],
    reply_to_message_id: int | None = None,
    caption: str | None = None,
) -> list[str]:
    """Send images (or single videos) to a chat. Returns photo file_ids.

    `caption` (HTML) lands on the first item of the group.
    """
    fids: list[str] = []
    if not filepaths:
        return fids

    # If only 1 file, send it directly
    if len(filepaths) == 1:
        path = filepaths[0]
        ext = os.path.splitext(path)[1].lower()
        is_video = ext in [".mp4", ".webm", ".gif", ".mov"]
        with open(path, "rb") as f:
            if is_video:
                bot.send_video(
                    chat_id,
                    f,
                    caption=caption,
                    parse_mode="HTML" if caption else None,
                    reply_to_message_id=reply_to_message_id,
                    **_video_send_params(path),
                )
            else:
                sent = bot.send_photo(
                    chat_id,
                    f,
                    caption=caption,
                    parse_mode="HTML" if caption else None,
                    reply_to_message_id=reply_to_message_id,
                )
                if sent.photo:
                    fids.append(sent.photo[-1].file_id)
        return fids

    # If multiple files, group them into chunks of 10
    chunk_size = 10
    for i in range(0, len(filepaths), chunk_size):
        chunk = filepaths[i:i + chunk_size]
        opened_files = []
        media = []
        try:
            for j, path in enumerate(chunk):
                ext = os.path.splitext(path)[1].lower()
                is_video = ext in [".mp4", ".webm", ".gif", ".mov"]
                f = open(path, "rb")
                opened_files.append(f)
                if is_video:
                    item = types.InputMediaVideo(f, **_video_send_params(path))
                else:
                    item = types.InputMediaPhoto(f)
                if caption and i == 0 and j == 0:
                    item.caption = caption
                    item.parse_mode = "HTML"
                media.append(item)
            responses = bot.send_media_group(
                chat_id, media, reply_to_message_id=reply_to_message_id
            )
            for m in responses:
                if m.photo:
                    fids.append(m.photo[-1].file_id)
        finally:
            for f in opened_files:
                f.close()
    return fids


def _cleanup(video_title: int) -> None:
    """Remove all files in the output folder that belong to this download."""
    for file in os.listdir(config.output_folder):
        if file.startswith(str(video_title)):
            os.remove(os.path.join(config.output_folder, file))




def _download_error_message(e: Exception | str, lang: str | None = None) -> str:
    """Map a yt-dlp / gallery-dl error to a message the user can act on."""
    err = str(e).lower()
    if isinstance(e, subprocess.CalledProcessError) and e.stderr:
        err += " " + e.stderr.lower()

    if "yamusic-album-pm-only" in err:
        return t("yamusic_album_pm_only", lang=lang)
    if "yamusic-playlist-pm-only" in err:
        return t("yamusic_playlist_pm_only", lang=lang)
    if "vk-audio-playlist-pm-only" in err:
        return t("vk_audio_playlist_pm_only", lang=lang)
    if "vk-audio-needs-cookies" in err:
        return t("vk_audio_needs_cookies", lang=lang)
    if "vk music api requires verification" in err:
        return t("vk_audio_verification", lang=lang)
    if "confirm your age" in err or "inappropriate for some users" in err:
        return t("err_age_restricted", lang=lang)
    if "members-only" in err or "join this channel" in err:
        return t("err_members", lang=lang)
    if "premieres in" in err or "live event will begin" in err:
        return t("err_premiere", lang=lang)
    if "private video" in err or "is private" in err or "private account" in err:
        return t("err_private", lang=lang)
    if "[youtube]" in err and ("sign in" in err or "rate-limited" in err):
        return t("err_yt_ratelimit", lang=lang)
    if "isn't available to everyone" in err or "certain audiences" in err:
        return t("err_restricted", lang=lang)
    if "threads-quoted-post-needs-cookies" in err:
        return t("err_threads_quoted_needs_cookies", lang=lang)
    if "threads-quoted-post-unavailable" in err:
        return t("err_threads_quoted_unavailable", lang=lang)
    if "text-only or unsupported" in err:
        return t("err_text_only_post", lang=lang)
    if "log in to access" in err or "need to log in" in err:
        return t("err_login_required", lang=lang)
    if "requiring login" in err or "login required" in err or "rate-limit reached" in err:
        return t("err_login", lang=lang)
    if (
        "no video could be found" in err
        or "there is no video" in err
        or "no video formats found" in err
    ):
        return t("err_no_video", lang=lang)
    if "video unavailable" in err or "content isn't available" in err:
        return t("err_unavailable", lang=lang)
    return t("err_generic", lang=lang)


def check_url(content: str, message, image: bool = False) -> dict:
    match = re.search(r"https?://\S+", content)
    url = canonical_url(match.group(0)) if match else content

    if not urlparse(url).scheme:
        bot.reply_to(message, t("invalid_url"))
        return {"success": False}

    if not _validate_url(message, url, image):
        return {"success": False}

    return {"success": True, "url": url}


def enqueue_download(
    message,
    content,
    audio: bool = False,
    format_id: str | None = None,
    forward: bool = False,
    image: bool = False,
    gif: bool = False,
    nocache: bool = False,
) -> None:
    forbidden = False
    if whitelist is not None and message.from_user.id not in whitelist:
        forbidden = True

    if blacklist is not None and message.from_user.id in blacklist:
        forbidden = True

    if forbidden:
        bot.reply_to(message, t("not_allowed"))
        return

    if not content:
        bot.reply_to(message, t("invalid_url"))
        return

    check = check_url(content, message, image)
    if not check["success"]:
        return

    url = check["url"]
    if not audio and _is_photo_url(url):
        # pixiv (and its phixiv alias) is image-only: gallery-dl, not yt-dlp
        image = True
    user_id = message.from_user.id

    with queue_lock:
        pending = active_user_downloads.get(user_id, 0) + queued_user_downloads.get(
            user_id, 0
        )
        if pending >= max_user_concurrent_downloads:
            bot.reply_to(
                message,
                t("too_many_downloads", limit=max_user_concurrent_downloads),
            )
            return

        queued_user_downloads[user_id] = queued_user_downloads.get(user_id, 0) + 1
        should_notify_queue = (
            active_global_downloads >= max_global_concurrent_downloads
            or download_queue.qsize() > 0
        )

        global queue_seq
        queue_seq += 1
        download_queue.put(
            (
                0 if _is_light_job(audio, image) else 1,
                queue_seq,
                {
                    "message": message,
                    "url": url,
                    "audio": audio,
                    "format_id": format_id,
                    "forward": forward,
                    "user_id": user_id,
                    "image": image,
                    "gif": gif,
                    "nocache": nocache,
                },
            )
        )
        position = download_queue.qsize()

    if should_notify_queue:
        bot.reply_to(
            message,
            t(
                "queued_position",
                position=position,
                eta=_fmt_eta(gate.eta() * position),
            ),
        )


def _perform_download(
    message,
    url: str,
    audio: bool = False,
    format_id: str | None = None,
    forward: bool = False,
    image: bool = False,
    gif: bool = False,
    nocache: bool = False,
) -> None:
    set_lang(message.from_user)
    if nocache:
        # Explicit re-download: drop the row first so a stale file_id (or a
        # stale soundtrack) can never win, even if this download fails later.
        cache_drop(url)
        access_log(f"cache dropped (/nocache): {url}")
    # A one-off /gif request must never be served from the video cache: a
    # cached video file_id cannot be replayed as an animation.
    if (
        not nocache
        and not format_id
        and not gif
        and _cached_delivery(message, url, audio=audio)
    ):
        access_log(f"delivered from cache (PM): {url}")
        log_event(
            message.from_user.id,
            "pm",
            url,
            kind=_cache_kind(url),
            route="cache",
            chat_id=message.chat.id,
        )
        return
    msg = bot.reply_to(
        message,
        t("downloading_images") if image else t("downloading"),
        parse_mode="HTML",
    )
    video_title = round(time.time() * 1000)
    t0 = time.time()
    # one shared queue for PM, guest and inline downloads
    gate_entry = gate.acquire(small=_is_light_job(audio, image))

    # live status on the message above: stage updates + heartbeat pulses
    tracker = StatusTracker(
        _pm_editor(message, msg), lang=get_user_lang(message.from_user)
    )

    def pm_stage(text: str) -> None:
        tracker.stage(escape(text))

    pm_stage(t("downloading_images") if image else t("downloading"))

    ydl_opts: yt_dlp._Params = {}
    cookie_file = None
    try:
        ydl_opts = _build_ydl_opts(
            video_title,
            format_id
            or (
                "ba/b"
                if audio
                else functools.partial(
                    _select_format, max_height=_user_max_height(message.from_user.id)
                )
            ),
            max_filesize,
            audio=audio,
            on_stage=lambda name: pm_stage(t(f"stage_{name}")),
        )
        ydl_opts["progress_hooks"] = [_make_progress_hook(message, msg, tracker)]

        user_id = message.from_user.id
        result = db_query(
            "SELECT cookie_data FROM user_cookies WHERE user_id = ?",
            (user_id,),
            fetchone=True,
        )
        decrypted_data = decrypt_cookie(result[0]) if result else None
        cookie_file = None
        cookie_attempt_file = None
        # Instagram public posts extract anonymously; authenticated automated
        # calls get the account flagged ("we suspect automatic behaviour"), so
        # attach cookies only when the anonymous attempt is blocked.
        anonymous_first = platform_for_url(url) == "instagram"


        def _attach_cookies() -> str | None:
            nonlocal cookie_file, cookie_attempt_file
            if decrypted_data:
                path = f"{config.output_folder}/cookies_{user_id}.txt"
                with open(path, "w") as f:
                    f.write(decrypted_data)
            else:
                # fall back to admin-managed global cookies for this platform
                path = _cookie_for(url, f"pm_{user_id}")
            if path:
                cookie_file = path
                # yt-dlp overwrites the cookie file it is given (Instagram
                # clears the sessionid on a login redirect) — keep a pristine
                # copy for the mobile-API retry
                cookie_attempt_file = (
                    _cookie_copy(path, "app")
                    if platform_for_url(url) == "instagram"
                    else None
                )
                ydl_opts["cookiefile"] = path
            return path

        if not anonymous_first:
            _attach_cookies()

        if yamusic_non_track(url):
            # artist pages etc.: still unsupported (tracks, albums and
            # playlists are handled by the official API below)
            raise DownloadError(t("yamusic_track_only"))

        def _finish_album(album_files: list[str], caption_title: str) -> None:
            """Deliver an album and finish the PM job (shared by photo posts,
            Threads carousels and Instagram carousel playlists)."""
            pm_stage(t("sending_files"))
            sent_fids: list[str] = []
            for send_attempt in range(max_retries + 1):
                try:
                    sent_fids = send_image_group(
                        message.chat.id,
                        album_files,
                        reply_to_message_id=message.message_id,
                        caption=_title_link(url, caption_title, "📸"),
                    )
                    break
                except Exception as e:
                    if send_attempt < max_retries:
                        print(f"Send retry {send_attempt + 1}/{max_retries} for album {url}: {e}")
                        time.sleep(retry_delay)
                        continue
                    raise

            # mixed albums can't replay from the cache (no per-item kind)
            if sent_fids and not any(_is_video_file(p) for p in album_files):
                _cache_store(
                    url,
                    "photo",
                    file_ids=",".join(sent_fids[:10]),
                    title=caption_title,
                )
            log_event(
                message.from_user.id,
                "pm",
                url,
                kind="photo",
                bytes_=sum(
                    os.path.getsize(p) for p in album_files if os.path.exists(p)
                ),
                duration=time.time() - t0,
                route="direct",
                chat_id=message.chat.id,
            )
            bot.delete_message(message.chat.id, msg.message_id)

        # Threads carousels can mix photos and videos — fetch them here and
        # deliver as one album instead of the single video yt-dlp returns
        carousel_files: list[str] = []
        carousel_title = ""
        if not image and platform_for_url(url) == "threads":
            carousel_files, carousel_title = _fetch_threads_carousel(
                url, config.output_folder, video_title, cookie_file=cookie_file
            )
            if carousel_files:
                image = True
        if (
            not image
            and not audio
            and platform_for_url(url) == "threads"
            and cookie_file
            and _threads_quote_unavailable_at(url, cookie_file)
        ):
            # The crawler page hides login-only quoted attachments; ask the
            # web GraphQL API with the user's session cookies.
            items, caption_title = _fetch_threads_graphql_media(url, cookie_file)
            if items:
                fallback_files = _download_threads_items(
                    items, config.output_folder, video_title
                )
                if fallback_files:
                    _finish_album(fallback_files, caption_title)
                    return
        if image:
            downloaded_files = carousel_files
            caption_title = carousel_title
            if not downloaded_files:
                for attempt in range(max_retries + 1):
                    downloaded_files, caption_title = _fetch_images(
                        url, token=video_title, cookie_file=cookie_file
                    )
                    if downloaded_files:
                        break
                    if attempt < max_retries:
                        _cleanup(video_title)
                        print(f"Retry {attempt + 1}/{max_retries} for image {url}")
                        time.sleep(retry_delay)
            if not downloaded_files:
                raise MissingInfoError("No downloaded images found")

            _finish_album(downloaded_files, caption_title)
        elif yamusic_track_id(url):
            # Yandex Music: official API with an OAuth token (yt-dlp's web
            # handlers are dead — the site serves its SPA page to them)
            ypath, _yinfo = _fetch_yamusic_track(url, config.output_folder)
            # song/artist live in the mp3's ID3 tags; the caption below the
            # player is just a link back to the service
            download = {"filepath": ypath, "webpage_url": url}
            pm_stage(t("sending_file"))
            sent_file_id = _send_media(message, download, audio, forward, url)
            if sent_file_id and not audio and not forward:
                _cache_store(
                    url, "audio", file_id=sent_file_id,
                    title=(_yinfo or {}).get("title") or "",
                )
            log_event(
                message.from_user.id,
                "pm",
                url,
                kind="audio",
                bytes_=(os.path.getsize(ypath) if os.path.exists(ypath) else 0),
                duration=time.time() - t0,
                route="direct",
                chat_id=message.chat.id,
            )
            if forward:
                tracker.stop()
                bot.edit_message_text(
                    chat_id=message.chat.id,
                    message_id=msg.message_id,
                    text=t("file_forwarded"),
                )
            else:
                bot.delete_message(message.chat.id, msg.message_id)
        elif yamusic_album_id(url):
            # Yandex Music album: one API request gives the track list, each
            # track is downloaded and delivered as its own audio message
            def _album_stage(done: int, total: int, _title: str) -> None:
                pm_stage(t("yamusic_album_progress", i=done, n=total))

            ypaths, yinfos, yalbum = _fetch_yamusic_album(
                url, config.output_folder, on_track=_album_stage
            )
            pm_stage(t("sending_files"))
            total_bytes = 0
            for idx, (ypath, _yinfo) in enumerate(zip(ypaths, yinfos)):
                track_url = _yinfo.get("webpage_url") or url
                download = dict(_yinfo)
                download["filepath"] = ypath
                download["webpage_url"] = track_url
                sent_file_id = _edit_with_flood_retry(
                    _send_media, message, download, True, forward, track_url
                )
                if os.path.exists(ypath):
                    total_bytes += os.path.getsize(ypath)
                if sent_file_id and not forward:
                    # cache each track under its own URL — a later single
                    # track request is then served instantly
                    _cache_store(
                        track_url,
                        "audio",
                        file_id=sent_file_id,
                        title=_yinfo.get("title") or "",
                    )
                if idx + 1 < len(ypaths):
                    # stay under Telegram's per-chat message rate
                    time.sleep(1)
            if yalbum.get("truncated"):
                bot.send_message(
                    message.chat.id,
                    t(
                        "yamusic_album_truncated",
                        limit=yalbum.get("limit") or 50,
                    ),
                    reply_to_message_id=message.message_id,
                )
            log_event(
                message.from_user.id,
                "pm",
                url,
                kind="audio",
                bytes_=total_bytes,
                duration=time.time() - t0,
                route="direct",
                chat_id=message.chat.id,
            )
            if forward:
                tracker.stop()
                bot.edit_message_text(
                    chat_id=message.chat.id,
                    message_id=msg.message_id,
                    text=t("file_forwarded"),
                )
            else:
                bot.delete_message(message.chat.id, msg.message_id)
        elif yamusic_playlist_id(url):
            # Yandex Music playlist (share UUID or legacy user/kind link):
            # each track is downloaded and delivered as its own audio message
            def _playlist_stage(done: int, total: int, _title: str) -> None:
                pm_stage(t("yamusic_playlist_progress", i=done, n=total))

            ypaths, yinfos, yplaylist = _fetch_yamusic_playlist(
                url, config.output_folder, on_track=_playlist_stage
            )
            pm_stage(t("sending_files"))
            total_bytes = 0
            for idx, (ypath, _yinfo) in enumerate(zip(ypaths, yinfos)):
                track_url = _yinfo.get("webpage_url") or url
                download = dict(_yinfo)
                download["filepath"] = ypath
                download["webpage_url"] = track_url
                sent_file_id = _edit_with_flood_retry(
                    _send_media, message, download, True, forward, track_url
                )
                if os.path.exists(ypath):
                    total_bytes += os.path.getsize(ypath)
                if sent_file_id and not forward:
                    # cache each track under its own URL, like albums do
                    _cache_store(
                        track_url,
                        "audio",
                        file_id=sent_file_id,
                        title=_yinfo.get("title") or "",
                    )
                if idx + 1 < len(ypaths):
                    # stay under Telegram's per-chat message rate
                    time.sleep(1)
            if yplaylist.get("truncated"):
                bot.send_message(
                    message.chat.id,
                    t(
                        "yamusic_playlist_truncated",
                        limit=yplaylist.get("limit") or 50,
                    ),
                    reply_to_message_id=message.message_id,
                )
            log_event(
                message.from_user.id,
                "pm",
                url,
                kind="audio",
                bytes_=total_bytes,
                duration=time.time() - t0,
                route="direct",
                chat_id=message.chat.id,
            )
            if forward:
                tracker.stop()
                bot.edit_message_text(
                    chat_id=message.chat.id,
                    message_id=msg.message_id,
                    text=t("file_forwarded"),
                )
            else:
                bot.delete_message(message.chat.id, msg.message_id)
        elif vk_audio_playlist_id(url):
            # VK audio playlist: private web API with admin-uploaded VK
            # cookies; each track is delivered as its own audio message
            def _vk_album_stage(done: int, total: int, _title: str) -> None:
                pm_stage(t("vk_audio_progress", i=done, n=total))

            vpaths, vinfos, vplaylist = _fetch_vk_audio_playlist(
                url,
                config.output_folder,
                on_track=_vk_album_stage,
                file_prefix=f"{video_title}_",
            )
            pm_stage(t("sending_files"))
            total_bytes = 0
            for idx, (vpath, _vinfo) in enumerate(zip(vpaths, vinfos)):
                download = dict(_vinfo)
                download["filepath"] = vpath
                download["webpage_url"] = url
                _edit_with_flood_retry(
                    _send_media, message, download, True, forward, url
                )
                if os.path.exists(vpath):
                    total_bytes += os.path.getsize(vpath)
                if idx + 1 < len(vpaths):
                    # stay under Telegram's per-chat message rate
                    time.sleep(1)
            if vplaylist.get("truncated"):
                bot.send_message(
                    message.chat.id,
                    t(
                        "vk_audio_truncated",
                        limit=vplaylist.get("limit") or 50,
                    ),
                    reply_to_message_id=message.message_id,
                )
            log_event(
                message.from_user.id,
                "pm",
                url,
                kind="audio",
                bytes_=total_bytes,
                duration=time.time() - t0,
                route="direct",
                chat_id=message.chat.id,
            )
            if forward:
                tracker.stop()
                bot.edit_message_text(
                    chat_id=message.chat.id,
                    message_id=msg.message_id,
                    text=t("file_forwarded"),
                )
            else:
                bot.delete_message(message.chat.id, msg.message_id)
        else:
            chain = _proxy_chain()
            retried_with_cookies = False
            tried_app_api = False
            for attempt in range(max_retries + 1):
                try:
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        info = ydl.extract_info(
                            _ig_story_url(_ig_share_url(url)), download=True
                        )
                    break
                except (DownloadError, ExtractorError, DownloadCancelled) as e:
                    if (
                        anonymous_first
                        and not ydl_opts.get("cookiefile")
                        and not retried_with_cookies
                        and _is_auth_error(e)
                    ):
                        # anonymous extraction is blocked — only now use cookies
                        retried_with_cookies = True
                        if _attach_cookies():
                            access_log(
                                "instagram anonymous extraction failed — "
                                "retrying with cookies"
                            )
                            _cleanup(video_title)
                            continue
                    if (
                        ydl_opts.get("cookiefile")
                        and platform_for_url(url) == "instagram"
                        and _is_ig_cookie_probe_error(e)
                    ):
                        if not tried_app_api:
                            # app-session cookies are rejected by the web
                            # media-info call — probe the mobile API that
                            # matches the stored session first, then try it:
                            # a dead session makes yt-dlp crash on `items`
                            tried_app_api = True
                            probe_file = cookie_attempt_file or cookie_file or ""
                            ok, summary = (
                                _ig_app_probe(url, probe_file)
                                if probe_file
                                else (False, "no cookie file")
                            )
                            access_log(
                                f"instagram app API probe ({'ok' if ok else 'fail'}): "
                                f"{summary}"
                            )
                            _use_ig_app_api(ydl_opts)
                            if cookie_attempt_file:
                                ydl_opts["cookiefile"] = cookie_attempt_file
                            access_log(
                                "instagram web API rejected the cookies — "
                                "retrying with the app API"
                            )
                            _cleanup(video_title)
                            continue
                        access_log(
                            "instagram rejected the cookies on both APIs — "
                            "retrying without cookies"
                        )
                        _use_ig_web_api(ydl_opts)
                        ydl_opts.pop("cookiefile", None)
                        _cleanup(video_title)
                        continue
                    if (
                        ydl_opts.get("cookiefile")
                        and tried_app_api
                        and platform_for_url(url) == "instagram"
                    ):
                        # the app API answered (dead session / login wall):
                        # restore the web extractor and go anonymous
                        access_log(
                            f"instagram app API attempt failed: {str(e)[:100]}"
                        )
                        _use_ig_web_api(ydl_opts)
                        ydl_opts.pop("cookiefile", None)
                        _cleanup(video_title)
                        continue
                    if _is_transient_error(e) and attempt < max_retries:
                        _cleanup(video_title)
                        # auth/bot-check: walk the proxy chain
                        # (direct → random relay VPS → home connection)
                        if _is_auth_error(e):
                            next_proxy = chain[min(attempt + 1, len(chain) - 1)]
                            if next_proxy:
                                access_log(
                                    f"retrying via proxy {next_proxy}: {str(e)[:100]}"
                                )
                                ydl_opts["proxy"] = next_proxy
                            try:
                                pm_stage(_route_label(attempt + 1, next_proxy))
                            except Exception:
                                pass
                        # YouTube bot check ("sign in to confirm..."): the TV
                        # client is challenged less aggressively
                        if "sign in" in str(e).lower() and platform_for_url(url) == "youtube":
                            ydl_opts.setdefault("extractor_args", {})[
                                "youtube"
                            ] = {"player_client": ["tv"]}
                        print(f"Retry {attempt + 1}/{max_retries} for {url}: {e}")
                        time.sleep(retry_delay)
                        continue
                    raise

            if (
                platform_for_url(url) == "instagram"
                and len((info or {}).get("entries") or []) > 1
            ):
                # Instagram carousel: yt-dlp's playlist has every item (video
                # formats, photo thumbnails) — deliver it as one album
                album = _ig_carousel_files(
                    info,
                    [
                        os.path.join(config.output_folder, name)
                        for name in os.listdir(config.output_folder)
                        if name.startswith(str(video_title))
                    ],
                )
                if album:
                    _finish_album(
                        album, info.get("description") or info.get("title") or ""
                    )
                    return

            download = _get_downloaded_file(info)

            pm_stage(t("sending_file"))

            sent_file_id = None
            for send_attempt in range(max_retries + 1):
                try:
                    sent_file_id = _send_media(
                        message,
                        download,
                        audio,
                        forward,
                        url,
                        on_stage=lambda: pm_stage(t("stage_converting")),
                        force_gif=gif,
                    )
                    break
                except Exception as e:
                    if send_attempt < max_retries:
                        print(
                            f"Send retry {send_attempt + 1}/{max_retries} for {url}: {e}"
                        )
                        time.sleep(retry_delay)
                        continue
                    raise

            if sent_file_id and not forward and not download.get("is_gif"):
                if audio:
                    # soundtrack of a video — kept apart so the plain link
                    # keeps serving the video from the cache
                    cache_store_audio(
                        url, sent_file_id, download.get("title") or ""
                    )
                else:
                    _cache_store(
                        url,
                        "audio" if download.get("is_audio") else "video",
                        file_id=sent_file_id,
                        title=download.get("title") or "",
                    )

            log_event(
                message.from_user.id,
                "pm",
                url,
                kind="audio" if (audio or download.get("is_audio")) else "video",
                bytes_=(os.path.getsize(download["filepath"])
                        if os.path.exists(download.get("filepath", ""))
                        else 0),
                duration=time.time() - t0,
                route=_route_name(ydl_opts.get("proxy")),
                chat_id=message.chat.id,
                transcoded=bool(download.get("transcoded")),
            )

            if forward:
                tracker.stop()
                bot.edit_message_text(
                    chat_id=message.chat.id,
                    message_id=msg.message_id,
                    text=t("file_forwarded"),
                )
            else:
                bot.delete_message(message.chat.id, msg.message_id)
    except MissingInfoError:
        log_event(
            message.from_user.id,
            "pm",
            url,
            ok=False,
            error="no media found",
            duration=time.time() - t0,
            route=_route_name(ydl_opts.get("proxy")),
            chat_id=message.chat.id,
        )
        if (
            platform_for_url(url) == "threads"
            and _threads_quote_unavailable_at(url, cookie_file)
        ):
            key = (
                "err_threads_quoted_unavailable"
                if _threads_cookie_header(cookie_file)
                else "err_threads_quoted_needs_cookies"
            )
            text = t(key)
        else:
            text = t("no_media_found")
        bot.edit_message_text(
            text,
            message.chat.id,
            msg.message_id,
        )
    except (DownloadError, ExtractorError, subprocess.CalledProcessError) as e:
        if (
            platform_for_url(url) == "threads"
            and _is_text_only_post_error(e)
            and _threads_quote_unavailable_at(url, cookie_file)
        ):
            e = DownloadError(
                "threads-quoted-post-unavailable"
                if _threads_cookie_header(cookie_file)
                else "threads-quoted-post-needs-cookies"
            )
        if (
            not image
            and _is_no_video_error(e)
            and not _is_text_only_post_error(e)
        ):
            # photo post (e.g. Instagram carousel): retry via gallery-dl
            access_log(f"no video in post, retrying as images (PM): {url}")
            try:
                bot.delete_message(message.chat.id, msg.message_id)
            except Exception:
                pass
            _cleanup(video_title)
            # the nested call takes its own gate slot — free ours first
            gate.release(gate_entry)
            gate_entry = None
            tracker.stop()
            _perform_download(
                message, url, audio=False, format_id=None, forward=forward,
                image=True, gif=gif,
            )
            return
        maybe_notify_cookie_issue(url, e)
        log_event(
            message.from_user.id,
            "pm",
            url,
            ok=False,
            error=str(e)[:300],
            duration=time.time() - t0,
            route=_route_name(ydl_opts.get("proxy")),
            chat_id=message.chat.id,
        )
        bot.edit_message_text(
            f"{_download_error_message(e)}\n\n{str(e)[:300]}",
            message.chat.id,
            msg.message_id,
        )
    except DownloadCancelled:
        log_event(
            message.from_user.id,
            "pm",
            url,
            ok=False,
            error="too large",
            duration=time.time() - t0,
            route=_route_name(ydl_opts.get("proxy")),
            chat_id=message.chat.id,
        )
        bot.edit_message_text(
            t("download_cancelled", limit=round(max_filesize / 1_000_000)),
            message.chat.id,
            msg.message_id,
            parse_mode="MARKDOWN",
        )
    except Exception as e:
        print(f"Unexpected error for {url}: {e!r}")
        traceback.print_exc()
        log_event(
            message.from_user.id,
            "pm",
            url,
            ok=False,
            error=str(e)[:300],
            duration=time.time() - t0,
            route=_route_name(ydl_opts.get("proxy")),
            chat_id=message.chat.id,
        )
        bot.edit_message_text(
            t("unexpected_error"),
            message.chat.id,
            msg.message_id,
        )

    finally:
        tracker.stop()
        gate.release(gate_entry)
        for path in (cookie_file, cookie_attempt_file):
            if path and os.path.exists(path):
                os.remove(path)
        _cleanup(video_title)
        if msg:
            last_edited.pop(f"{message.chat.id}-{msg.message_id}", None)


def _download_worker() -> None:
    global active_global_downloads

    while True:
        _prio, _seq, task = download_queue.get()
        user_id = task.get("user_id")
        if not user_id:
            download_queue.task_done()
            continue

        incremented = False
        try:
            with queue_lock:
                active_global_downloads += 1
                active_user_downloads[user_id] = active_user_downloads.get(user_id, 0) + 1
                queued_user_downloads[user_id] = max(
                    0, queued_user_downloads.get(user_id, 0) - 1
                )
                if queued_user_downloads[user_id] == 0:
                    del queued_user_downloads[user_id]
                incremented = True

            _perform_download(
                task["message"],
                task["url"],
                task["audio"],
                task["format_id"],
                task["forward"],
                task.get("image", False),
                task.get("gif", False),
                task.get("nocache", False),
            )
        except Exception as e:
            print(f"Error in download worker for task from user {user_id}: {e}")
        finally:
            if incremented:
                with queue_lock:
                    active_global_downloads -= 1
                    active_user_downloads[user_id] = max(
                        0, active_user_downloads.get(user_id, 0) - 1
                    )
                    if active_user_downloads[user_id] == 0:
                        del active_user_downloads[user_id]
            download_queue.task_done() 


def log(message, text: str, media: str):
    if logs:
        if message.chat.type == "private":
            chat_info = "Private chat"
        else:
            chat_info = f"Group: *{message.chat.title}* (`{message.chat.id}`)"

        bot.send_message(
            logs,
            f"Download request ({media}) from @{message.from_user.username} ({message.from_user.id})\n\n{chat_info}\n\n{text}",
        )


def get_text(message):
    if len((message.text or "").split(" ")) < 2:
        reply = message.reply_to_message
        if reply is not None:
            # the link may live in a caption (e.g. replying to the bot's video)
            return reply.text or reply.caption or None
        return None
    return message.text.split(" ")[1]


@bot.message_handler(commands=["download"])
def download_command(message):
    text = get_text(message)
    if not text:
        bot.reply_to(
            message, t("usage_download"), parse_mode="MARKDOWN"
        )
        return

    log(message, text, "video")
    enqueue_download(message, text)


@bot.message_handler(commands=["nocache"])
def nocache_command(message):
    """Force a fresh download and replace the cached delivery."""
    url = _extract_url(message.text or "")
    if not url:
        reply = message.reply_to_message
        if reply is not None:
            url = _extract_url(
                (reply.text or "") + " " + (reply.caption or "")
            ) or _entities_url(reply)
    if not url:
        bot.reply_to(message, t("usage_nocache"), parse_mode="MARKDOWN")
        return

    log(message, url, "video")
    enqueue_download(message, url, nocache=True)


@bot.message_handler(commands=["audio"])
def download_audio_command(message):
    text = get_text(message)
    if not text:
        bot.reply_to(message, t("usage_audio"), parse_mode="MARKDOWN")
        return

    log(message, text, "audio")
    enqueue_download(message, text, True)


@bot.message_handler(commands=["gif"])
def download_gif_command(message):
    """One-off GIF request: send Twitter's GIF-as-MP4 as an animation."""
    text = get_text(message)
    if not text:
        bot.reply_to(message, t("usage_gif"), parse_mode="MARKDOWN")
        return

    log(message, text, "gif")
    enqueue_download(message, text, gif=True)


@bot.message_handler(commands=["image"])
def download_image_command(message):
    text = get_text(message)
    if not text:
        bot.reply_to(
            message, t("usage_image"), parse_mode="MARKDOWN"
        )
        return

    log(message, text, "image")
    enqueue_download(message, text, image=True)


@bot.message_handler(commands=["forward"])
def forward_command(message):
    if message.from_user.id not in forward_permissions:
        bot.reply_to(message, t("forward_not_allowed"))
        return

    if not forward_to:
        bot.reply_to(message, t("forward_not_configured"))
        return

    text = get_text(message)
    if not text:
        bot.reply_to(
            message, t("usage_forward"), parse_mode="MARKDOWN"
        )
        return

    log(message, text, "video")
    enqueue_download(message, text, forward=True)


@bot.message_handler(commands=["custom"])
def custom(message):
    forbidden = False
    if whitelist is not None and message.from_user.id not in whitelist:
        forbidden = True
    if blacklist is not None and message.from_user.id in blacklist:
        forbidden = True
    if forbidden:
        bot.reply_to(message, t("not_allowed"))
        return

    text = message.text if message.text else message.caption

    check = check_url(text, message)
    if not check["success"]:
        return

    url = check["url"]

    msg = bot.reply_to(message, t("getting_formats"))

    try:
        with yt_dlp.YoutubeDL({"socket_timeout": 30}) as ydl:
            info = ydl.extract_info(
                _ig_story_url(_ig_share_url(url)), download=False
            )
    except Exception:
        bot.edit_message_text(
            t("failed_formats"),
            message.chat.id,
            msg.message_id,
        )
        return

    formats = info.get("formats") or []

    global _format_counter
    data = {}
    with format_lock:
        while len(_format_registry) > 2000:
            first_key = next(iter(_format_registry))
            _format_registry.pop(first_key, None)

        for x in formats:
            if x.get("video_ext") == "none":
                continue
            resolution = x.get("resolution") or "unknown"
            ext = x.get("ext") or "unknown"
            label = f"{resolution}.{ext}"
            # Deduplicate by appending a counter when needed
            if label in data:
                label = f"{resolution}.{ext} ({x.get('format_id')})"
            fid = str(_format_counter)
            _format_counter += 1
            _format_registry[fid] = x["format_id"]
            data[label] = {"callback_data": fid}

    markup = quick_markup(data, row_width=2)

    bot.delete_message(msg.chat.id, msg.message_id)
    bot.reply_to(message, t("choose_format"), reply_markup=markup)




@bot.message_handler(commands=["id"])
def get_chat_id(message):
    bot.reply_to(message, message.chat.id)


@bot.message_handler(commands=["queue"])
def queue_command(message):
    st = gate.status()
    bot.reply_to(
        message,
        t(
            "queue_status",
            active=st["active"],
            waiting=st["waiting"],
            slots=st["slots"],
        ),
    )






@bot.message_handler(commands=["stats"])
def stats_command(message):
    """Admin report: usage, traffic, routes, errors, top users."""
    if not _is_admin(message):
        bot.reply_to(message, t("not_allowed"))
        return
    arg = (message.text or "").split()[1:]
    period = "7d"
    user_id = None
    for a in arg:
        if a.lower() in ("1d", "7d", "30d", "all"):
            period = a.lower()
        elif a.isdigit():
            user_id = int(a)
        elif a.startswith("@"):
            row = db_query(
                "SELECT user_id FROM access_users WHERE lower(username) = ?",
                (a[1:].lower(),),
                fetchone=True,
            )
            user_id = row[0] if row else None
            if user_id is None:
                bot.reply_to(message, t("stats_user_unknown", name=a))
                return
    bot.reply_to(message, _build_stats_report(period, user_id=user_id))


@bot.message_handler(commands=["quality"])
def quality_command(message):
    """Hidden per-user resolution cap (not advertised in the command menu)."""
    if not is_permitted(message.from_user):
        bot.reply_to(message, t("not_allowed"))
        return
    arg = (message.text or "").split()
    value = arg[1].lower() if len(arg) > 1 else ""
    valid = ("360", "480", "720", "1080", "1440", "2160", "original")
    if value not in valid:
        current = _user_max_height(message.from_user.id)
        bot.reply_to(
            message,
            t(
                "quality_hint",
                current="original" if current >= 4320 else current,
                choices=" · ".join(valid),
            ),
        )
        return
    height = 4320 if value == "original" else int(value)
    db_query(
        "INSERT OR REPLACE INTO bot_kv (key, value) VALUES (?, ?)",
        (f"quality:{message.from_user.id}", str(height)),
        commit=True,
    )
    access_log(f"QUALITY -> {value} | {user_tag(message.from_user)}")
    bot.reply_to(message, t("quality_saved", value=value))


@bot.message_handler(commands=["yamusic"])
def yamusic_command(message):
    """Link a Yandex account for Music downloads (OAuth device flow, admin)."""
    if not _is_admin(message):
        bot.reply_to(message, t("not_allowed"))
        return
    arg = (message.text or "").split()
    if len(arg) > 1 and arg[1].lower() in ("forget", "revoke", "off"):
        row = db_query(
            "SELECT value FROM bot_kv WHERE key = 'yandex_oauth'", fetchone=True
        )
        if row and row[0]:
            # kill the token on Yandex's side too, not just locally
            try:
                requests.post(
                    "https://oauth.yandex.ru/revoke_token",
                    data={
                        "access_token": decrypt_cookie(row[0]),
                        "client_id": yandex_oauth_client_id,
                        "client_secret": yandex_oauth_client_secret,
                    },
                    timeout=20,
                )
                access_log("yandex oauth token revoked at Yandex")
            except Exception as e:
                access_log(f"yamusic revoke request failed: {e!r}")
        db_query("DELETE FROM bot_kv WHERE key = 'yandex_oauth'", commit=True)
        access_log(f"yamusic token removed | {user_tag(message.from_user)}")
        bot.reply_to(message, t("yamusic_forgot"))
        return
    access_log(f"yamusic link requested | {user_tag(message.from_user)}")
    try:
        r = requests.post(
            "https://oauth.yandex.ru/device/code",
            data={
                "client_id": yandex_oauth_client_id,
                "device_id": f"yt-dlp-tg-{message.from_user.id}",
                "device_name": "Yandex Music Player",
            },
            timeout=20,
        ).json()
        code = r["user_code"]
    except Exception as e:
        access_log(f"yamusic device/code failed: {e!r}")
        bot.reply_to(message, f"❌ {e!r}"[:250])
        return
    url = r.get("verification_url") or "https://ya.ru/device"
    bot.reply_to(message, t("yamusic_code", url=url, code=code))
    threading.Thread(
        target=_yamusic_wait_token,
        args=(
            r["device_code"],
            message.chat.id,
            r.get("interval", 5),
            r.get("expires_in", 300),
        ),
        daemon=True,
    ).start()


def _yamusic_wait_token(
    device_code: str, chat_id: int, interval: int, expires_in: int
) -> None:
    """Poll the OAuth token endpoint until the user confirms the device code."""
    deadline = time.time() + expires_in
    while time.time() < deadline:
        time.sleep(interval)
        try:
            r = requests.post(
                "https://oauth.yandex.ru/token",
                data={
                    "grant_type": "device_code",
                    # Yandex calls it "code" (not "device_code") and demands
                    # the public client secret — see yandex-music-api's
                    # poll_device_token for the same shape
                    "code": device_code,
                    "client_id": yandex_oauth_client_id,
                    "client_secret": yandex_oauth_client_secret,
                },
                timeout=20,
            ).json()
        except Exception:
            continue
        if r.get("access_token"):
            db_query(
                "INSERT OR REPLACE INTO bot_kv (key, value) VALUES ('yandex_oauth', ?)",
                (encrypt_cookie(r["access_token"]),),
                commit=True,
            )
            access_log("yandex oauth token saved")
            bot.send_message(chat_id, t("yamusic_ok"))
            return
        error = r.get("error")
        if error in ("authorization_pending", "slow_down"):
            if error == "slow_down":
                interval += 2
            continue
        access_log(f"yamusic token poll failed: {str(error or r)[:100]}")
        bot.send_message(chat_id, t("yamusic_fail", error=str(error or r)[:100]))
        return
    bot.send_message(chat_id, t("yamusic_expired"))


@bot.message_handler(commands=["settings"])
def settings_command(message):
    """Admin bot settings (auto-report interval, etc)."""
    if not _is_admin(message):
        bot.reply_to(message, t("not_allowed"))
        return
    bot.reply_to(
        message, t("settings_report_hint"), reply_markup=_settings_markup()
    )


def _settings_markup() -> types.InlineKeyboardMarkup:
    current = _report_interval()
    labels = {
        "off": t("settings_off"),
        "1d": t("settings_1d"),
        "7d": t("settings_7d"),
        "30d": t("settings_30d"),
    }
    markup = types.InlineKeyboardMarkup(row_width=2)
    for key, label in labels.items():
        prefix = "✅ " if key == current else ""
        markup.add(
            types.InlineKeyboardButton(
                f"{prefix}{label}", callback_data=f"settings:{key}"
            )
        )
    return markup


# --- scheduled admin reports ------------------------------------------------





def _stats_report_loop() -> None:
    """Periodically DM the /stats report to the admin (see /settings)."""
    while True:
        try:
            period = _report_interval()
            interval = STATS_REPORT_PERIODS.get(period)
            if interval and admin_id:
                row = db_query(
                    "SELECT value FROM bot_kv WHERE key = 'stats_last_report'",
                    fetchone=True,
                )
                last = float(row[0]) if row and row[0] else 0.0
                if time.time() - last >= interval:
                    bot.send_message(
                        admin_id,
                        t("stats_auto_title", period=period)
                        + "\n\n"
                        + _build_stats_report(period),
                    )
                    db_query(
                        "INSERT OR REPLACE INTO bot_kv (key, value) VALUES ('stats_last_report', ?)",
                        (str(time.time()),),
                        commit=True,
                    )
        except Exception as e:
            print(f"stats report failed: {e}")
        time.sleep(3600)  # check hourly; on time within an hour of the schedule


def _is_admin(message) -> bool:
    return bool(admin_id and message.from_user and message.from_user.id == admin_id)


def _resolve_user_id(arg: str | None, message) -> int | None:
    """Resolve a user id from an argument (id / @username) or a replied message."""
    if arg:
        arg = arg.strip()
        if arg.lstrip("-").isdigit():
            return int(arg)
        if arg.startswith("@"):
            row = db_query(
                "SELECT user_id FROM access_users WHERE username = ?",
                (arg[1:],),
                fetchone=True,
            )
            return row[0] if row else None
    if message.reply_to_message and message.reply_to_message.from_user:
        return message.reply_to_message.from_user.id
    return None


@bot.message_handler(commands=["allow", "deny", "ban"])
def access_manage_command(message):
    if not _is_admin(message):
        bot.reply_to(message, t("admin_only"))
        return

    parts = (message.text or "").split(maxsplit=1)
    target_id = _resolve_user_id(parts[1] if len(parts) > 1 else None, message)
    if target_id is None:
        bot.reply_to(
            message,
            t("access_usage"),
            parse_mode="HTML",
        )
        return

    command = parts[0].split("@")[0]
    if command in ("/deny", "/ban"):
        db_query(
            "UPDATE access_users SET status = 'banned' WHERE user_id = ?",
            (target_id,),
            commit=True,
        )
        if get_access_status(target_id) is None:
            db_query(
                "INSERT INTO access_users (user_id, status, first_seen, last_seen) VALUES (?, 'banned', ?, ?)",
                (
                    target_id,
                    datetime.datetime.now().isoformat(timespec="seconds"),
                    datetime.datetime.now().isoformat(timespec="seconds"),
                ),
                commit=True,
            )
        access_log(f"ACCESS DENIED by admin | id={target_id}")
        bot.reply_to(message, t("access_banned_reply", user_id=target_id))
        try:
            bot.send_message(target_id, t("notify_banned", lang=_lang_of(target_id)))
        except Exception:
            pass
    else:
        db_query(
            "UPDATE access_users SET status = 'allowed' WHERE user_id = ?",
            (target_id,),
            commit=True,
        )
        if get_access_status(target_id) is None:
            db_query(
                "INSERT INTO access_users (user_id, status, first_seen, last_seen) VALUES (?, 'allowed', ?, ?)",
                (
                    target_id,
                    datetime.datetime.now().isoformat(timespec="seconds"),
                    datetime.datetime.now().isoformat(timespec="seconds"),
                ),
                commit=True,
            )
        access_log(f"ACCESS GRANTED by admin | id={target_id}")
        bot.reply_to(message, t("access_granted_reply", user_id=target_id))
        try:
            bot.send_message(target_id, t("notify_granted", lang=_lang_of(target_id)))
        except Exception:
            pass


@bot.message_handler(commands=["pending"])
def pending_command(message):
    if not _is_admin(message):
        bot.reply_to(message, t("admin_only"))
        return

    rows = db_query(
        "SELECT user_id, username, first_name, last_name, first_seen FROM access_users WHERE status = 'pending' ORDER BY first_seen"
    )
    if not rows:
        bot.reply_to(message, t("pending_none"))
        return

    lines = []
    for user_id, username, first_name, last_name, first_seen in rows:
        name = " ".join(p for p in [first_name, last_name] if p) or "-"
        lines.append(
            f"<code>{user_id}</code> @{username or '-'} | {escape(name)} | {first_seen}"
        )
    bot.reply_to(
        message,
        t("pending_header") + "\n".join(lines),
        parse_mode="HTML",
    )


@bot.message_handler(commands=["users"])
def users_command(message):
    if not _is_admin(message):
        bot.reply_to(message, t("admin_only"))
        return

    rows = db_query(
        "SELECT user_id, username, first_name, last_name, status, last_seen FROM access_users ORDER BY last_seen DESC LIMIT 50"
    )
    if not rows:
        bot.reply_to(message, t("users_none"))
        return

    status_icons = {"allowed": "✅", "pending": "⏳", "banned": "⛔"}
    lines = []
    for user_id, username, first_name, last_name, status, last_seen in rows:
        name = " ".join(p for p in [first_name, last_name] if p) or "-"
        icon = status_icons.get(status, "❓")
        # tg://user?id= opens the DM even for users without a username
        link = f'<a href="tg://user?id={user_id}">{escape(name)}</a>'
        lines.append(
            f"{icon} <code>{user_id}</code> {link} @{username or '-'} | {last_seen}"
        )
    bot.reply_to(
        message, t("users_header") + "\n".join(lines), parse_mode="HTML"
    )


@bot.message_handler(commands=["checkcookies"])
def checkcookies_command(message):
    if not _is_admin(message):
        bot.reply_to(message, t("admin_only"))
        return

    rows = global_cookie_platforms()
    if not rows:
        bot.reply_to(message, t("cookies_not_loaded"))
        return

    bot.reply_to(message, t("cookies_checking"))
    results = []
    for platform in rows:
        ok, detail = validate_platform_cookies(platform, manual=True)
        results.append(
            t(
                "cookie_result_line",
                icon="✅" if ok else "⚠️",
                platform=platform,
                detail=t("cookie_check_ok") if ok else escape(detail[:150]),
            )
        )
        access_log(
            f"cookie-check {platform}: "
            + ("OK" if ok and detail == "ok" else f"skip ({detail})" if ok else f"FAIL {detail}")
        )
    bot.reply_to(
        message,
        t("cookies_check_results", results="\n".join(results)),
        parse_mode="HTML",
    )


# ---------------------------------------------------------------------------
# Guest mode & inline mode: results delivered through the HTTPS tunnel
# ---------------------------------------------------------------------------

tunnel: FileTunnel | None = None

_URL_RE = re.compile(r"https?://\S+")


def _extract_url(text: str | None) -> str | None:
    match = _URL_RE.search(text or "")
    return canonical_url(match.group(0)) if match else None


def _entities_url(message) -> str | None:
    """Original URL hidden behind a `text_link` entity.

    Bot result captions carry a short `source` label whose real URL lives in
    the caption entity, not in the plain text — without this a reply to the
    bot's own video cannot find the link. The source link is appended last, so
    the last URL-bearing entity wins.
    """
    if message is None:
        return None
    entities = list(getattr(message, "entities", None) or []) + list(
        getattr(message, "caption_entities", None) or []
    )
    for entity in reversed(entities):
        link = getattr(entity, "url", None)
        if link:
            return canonical_url(link)
    return None


_GUEST_AUDIO_RE = re.compile(
    r"аудио|звук|трек|песн|музык|audio|sound|song|music", re.IGNORECASE
)


def _guest_wants_audio(text: str | None) -> bool:
    """Guest request explicitly asks for the soundtrack.

    Keywords are matched outside URLs: a bare `soundcloud.com` or a path like
    `/audio/` in the link must not flip the mode on its own.
    """
    return bool(_GUEST_AUDIO_RE.search(_URL_RE.sub(" ", text or "")))


# `/nocache` (or a bare `nocache`) anywhere outside a URL: guest/inline queries
# have no command parsing, so the token is stripped from the request text.
_NOCACHE_RE = re.compile(r"(?:^|\s)/?nocache(?:\s|$)", re.IGNORECASE)


def _wants_nocache(text: str | None) -> bool:
    """True when the request asks to bypass the delivery cache (/nocache)."""
    return bool(_NOCACHE_RE.search(_URL_RE.sub(" ", text or "")))










def _route_label(idx: int, proxy: str | None, lang: str | None = None) -> str:
    if idx == 0:
        return t("route_direct", lang=lang)
    if proxy and proxy == fallback_proxy_url:
        return t("route_home", lang=lang)
    return t("route_mirror", lang=lang, n=idx)


# hosts where the media id lives in the path — any query is tracking noise






def _partial_result_url(result_url: str) -> bool:
    """A cached result pointing at a yt-dlp `.part` leftover (old bug).

    Guest deliveries used to publish aborted downloads as `video.part`; the
    minted file_id is truncated, so replaying it would keep the bug alive for
    the whole cache TTL. Such rows are dropped and the link is re-downloaded.
    """
    name = unquote(urlparse(result_url or "").path.rsplit("/", 1)[-1])
    return name.lower().endswith(".part")


def _cached_delivery(message, url: str, audio: bool = False) -> bool:
    """Send cached media instantly in a private chat. True if delivered.

    `audio=True` (`/audio`) prefers the stored soundtrack (`audio_file_id`);
    a plain request always serves the primary mode and never falls back to a
    soundtrack-only row.
    """
    key = _cache_key(url)
    row = db_query(
        "SELECT file_id, file_ids, kind, title, audio_file_id, result_url FROM tunnel_cache WHERE url = ? AND created_at > ?",
        (key, time.time() - cache_ttl),
        fetchone=True,
    )
    if not row:
        return False
    file_id, file_ids, kind, title, audio_file_id, result_url = row
    if _partial_result_url(result_url):
        db_query("DELETE FROM tunnel_cache WHERE url = ?", (key,), commit=True)
        return False
    if audio:
        audio_id = audio_file_id or (file_id if kind == "audio" else None)
        if not audio_id:
            return False
        try:
            bot.send_audio(
                message.chat.id,
                audio_id,
                caption=_title_link(url, title or "", "🎵"),
                parse_mode="HTML",
                reply_to_message_id=message.message_id,
                timeout=900,
            )
            return True
        except Exception as e:
            access_log(f"cached send failed, re-downloading: {str(e)[:100]}")
            return False
    try:
        if kind == "photo" and file_ids:
            fids = [f for f in file_ids.split(",") if f][:10]
            caption = _title_link(url, title or "")
            if len(fids) == 1:
                bot.send_photo(
                    message.chat.id,
                    fids[0],
                    caption=caption,
                    parse_mode="HTML",
                    reply_to_message_id=message.message_id,
                )
            else:
                media = [types.InputMediaPhoto(fid) for fid in fids]
                media[0].caption = caption
                media[0].parse_mode = "HTML"
                bot.send_media_group(
                    message.chat.id,
                    media,
                    reply_to_message_id=message.message_id,
                )
            return True
        if file_id and kind == "audio":
            bot.send_audio(
                message.chat.id,
                file_id,
                caption=_title_link(url, title or "", "🎵"),
                parse_mode="HTML",
                reply_to_message_id=message.message_id,
                timeout=900,
            )
            return True
        if file_id and kind != "photo":
            bot.send_video(
                message.chat.id,
                file_id,
                caption=_title_link(url, title or "", "🎬"),
                parse_mode="HTML",
                reply_to_message_id=message.message_id,
                supports_streaming=True,
                timeout=900,
            )
            return True
    except Exception as e:
        access_log(f"cached send failed, re-downloading: {str(e)[:100]}")
    return False




def _obtain_file_id(
    chat_id: int | None, filepath: str, send_params: dict | None = None
) -> str | None:
    """Mint a file_id by silently sending the file to a private chat (the
    message is deleted right after). Swapping media on inline/guest messages
    only works with file_id — URL-based swaps are rejected by Telegram.

    `send_params` overrides the probed audio attributes (duration/title/
    performer) — they are baked into the minted file_id.
    """
    if not chat_id or not filepath or not os.path.isfile(filepath):
        return None
    ext = os.path.splitext(filepath)[1].lower()
    is_video = ext in (".mp4", ".m4v", ".mov", ".webm")
    is_photo = ext in (".jpg", ".jpeg", ".png", ".webp")
    is_audio = ext in (".m4a", ".mp3", ".aac", ".ogg", ".opus", ".flac", ".wav")
    try:
        with open(filepath, "rb") as f:
            if is_video:
                sent = bot.send_video(
                    chat_id,
                    f,
                    disable_notification=True,
                    timeout=900,
                    supports_streaming=True,
                    # baked into the minted file_id — wrong values here would
                    # stick for the whole cache lifetime
                    **_video_send_params(filepath),
                )
                file_id = sent.video.file_id
            elif is_photo:
                sent = bot.send_photo(
                    chat_id, f, disable_notification=True, timeout=900
                )
                file_id = sent.photo[-1].file_id
            elif is_audio:
                sent = bot.send_audio(
                    chat_id,
                    f,
                    disable_notification=True,
                    timeout=900,
                    **(send_params if send_params is not None
                       else _audio_send_params(filepath)),
                )
                file_id = sent.audio.file_id
            else:
                sent = bot.send_document(
                    chat_id, f, disable_notification=True, timeout=900
                )
                file_id = sent.document.file_id
        try:
            bot.delete_message(chat_id, sent.message_id)
        except Exception:
            pass
        return file_id
    except Exception as e:
        access_log(f"file_id mint failed: {str(e)[:120]}")
        return None












def _image_number_key(path: str) -> tuple[int, object]:
    """Carousel order: `token_2.jpg` before `token_10.jpg`."""
    name = os.path.splitext(os.path.basename(path))[0]
    tail = name.rsplit("_", 1)[-1]
    return (0, int(tail)) if tail.isdigit() else (1, name)


def _fetch_gallery_caption(url: str, cookie: str | None) -> str:
    """Post caption for an image album (gallery-dl metadata, no download)."""
    cmd = [sys.executable, "-m", "gallery_dl", "-j", "-s"]
    if cookie:
        cmd.extend(["--cookies", cookie])
    cmd.append(url)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        data = json.loads(result.stdout)
    except Exception as e:
        access_log(f"gallery-dl caption failed for {url}: {str(e)[:120]}")
        return ""
    items = data if isinstance(data, list) else [data]
    for item in items:
        meta = item[-1] if isinstance(item, list) and item else item
        if not isinstance(meta, dict):
            continue
        description = meta.get("description")
        if description and str(description).strip():
            return str(description).strip()
    return ""


def _fetch_images(
    url: str, token: int | None = None, cookie_file: str | None = None
) -> tuple[list[str], str]:
    """Download images from a photo post. Returns (paths, caption text)."""
    url = _ig_story_url(_ig_share_url(url))
    token = token or round(time.time() * 1000)
    if platform_for_url(url) == "threads":
        # no gallery-dl extractor for Threads — scrape the crawler page JSON
        files, caption = _fetch_threads_images(
            url, config.output_folder, token, cookie_file=cookie_file
        )
        if files:
            return files, caption
    own_cookie = cookie_file is None
    # Instagram photo posts are public too: try gallery-dl anonymously before
    # touching the burner sessions (automated authenticated calls get flagged)
    anonymous_first = own_cookie and platform_for_url(url) == "instagram"
    if own_cookie and not anonymous_first:
        cookie_file = _cookie_for(url, "img")
    used_cookie = cookie_file
    retry_cookie = None

    def _run_gallery_dl(cookie: str | None) -> list[str]:
        cmd = [
            sys.executable,
            "-m",
            "gallery_dl",
            "-D",
            config.output_folder,
            "-f",
            f"{token}_{{num|id}}.{{extension}}",
            "--Print",
            "{filepath}",
        ]
        if cookie:
            cmd.extend(["--cookies", cookie])
        cmd.append(url)
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except Exception as e:
            access_log(f"gallery-dl failed for {url}: {str(e)[:120]}")
            return []
        files = [
            line.strip()
            for line in result.stdout.splitlines()
            if line.strip() and os.path.exists(line.strip())
        ]
        if not files:
            err = " ".join((result.stderr or "").split())[:300]
            access_log(
                f"gallery-dl produced no files for {url} "
                f"(rc={result.returncode}): {err or 'no stderr'}"
            )
        return files

    def _scan_output() -> list[str]:
        return [
            os.path.join(config.output_folder, name)
            for name in os.listdir(config.output_folder)
            if name.startswith(str(token)) and not _is_partial_download(name)
        ]

    files = _run_gallery_dl(cookie_file)
    if not files:
        # gallery-dl can write files but fail to print their paths
        files = _scan_output()
    if not files and own_cookie:
        # One retry with the next rotated cookie set: a stale session or a
        # transient Instagram error must not kill an otherwise valid post.
        for name in os.listdir(config.output_folder):
            if name.startswith(str(token)):
                try:
                    os.remove(os.path.join(config.output_folder, name))
                except OSError:
                    pass
        if anonymous_first:
            # anonymous attempt failed — fall back to the burner cookies
            cookie_file = _cookie_for(url, "img")
            if cookie_file:
                used_cookie = cookie_file
                files = _run_gallery_dl(cookie_file)
                if not files:
                    files = _scan_output()
        if not files:
            retry_cookie = _cookie_for(url, "img_retry")
            if retry_cookie:
                used_cookie = retry_cookie
                files = _run_gallery_dl(retry_cookie)
                if not files:
                    files = _scan_output()
    caption = ""
    if files and platform_for_url(url) == "instagram":
        caption = _fetch_gallery_caption(url, used_cookie)
    if own_cookie:
        for path in (cookie_file, retry_cookie):
            if path and os.path.exists(path):
                os.remove(path)
    # gallery-dl can print the same path more than once (e.g. download +
    # postprocess lines); a duplicated album item is worse than a missed one.
    files = sorted(set(files), key=_image_number_key)
    return files, caption


def _query_article(
    key: str,
    lang: str,
    url: str | None = None,
    button: bool = False,
    detail: str | None = None,
    result_id: str | None = None,
    markup: types.InlineKeyboardMarkup | None = None,
    title_key: str | None = None,
):
    """Build a text card result (hints and fallbacks). `key` selects strings.

    `detail` (raw error text) is appended so failures are self-explanatory.
    `markup` — inline keyboard. Required on cards that are edited later:
    Telegram only sends `chosen_inline_result.inline_message_id` for results
    that carry a keyboard. `title_key` overrides the result-list title (the
    Auto/Audio cards share one body text but need distinct titles).
    """
    if button and url:
        key_id = secrets.token_urlsafe(8)
        db_query(
            "INSERT OR REPLACE INTO pending_guest (key, url, created_at) VALUES (?, ?, ?)",
            (key_id, url, time.time()),
            commit=True,
        )
        markup = types.InlineKeyboardMarkup()
        markup.add(
            types.InlineKeyboardButton(
                t("btn_open_bot", lang=lang),
                url=f"https://t.me/{bot.user.username}?start=g_{key_id}",
            )
        )
    bot_username = getattr(getattr(bot, "user", None), "username", None)
    text = t(
        f"{key}_text",
        lang=lang,
        bot_name=f"@{bot_username}" if bot_username else "@botname",
    )
    if detail:
        text = f"{text}\n\n<code>{escape(detail[:300])}</code>"
    return types.InlineQueryResultArticle(
        id=result_id or key[:64],
        title=t(title_key or f"{key}_title", lang=lang),
        description=detail[:80] if detail else text[:80],
        input_message_content=types.InputTextMessageContent(text, parse_mode="HTML"),
        reply_markup=markup,
    )


def _query_media_result(
    idx: str, result_url: str, title: str, thumb: str | None, lang: str, url: str = ""
):
    """Build a media card pointing at the tunneled file."""
    title = (title or "media")[:80]
    ext = os.path.splitext(urlparse(result_url).path)[1].lower()
    caption = _title_link(url, title, "🎬")
    if ext in (".mp4", ".m4v") and thumb:
        return types.InlineQueryResultVideo(
            id=idx,
            video_url=result_url,
            mime_type="video/mp4",
            thumbnail_url=thumb,
            title=t("qr_dl_title", lang=lang, title=title),
            description=title,
            caption=caption,
            parse_mode="HTML",
        )
    return types.InlineQueryResultDocument(
        id=idx,
        document_url=result_url,
        title=t("qr_dl_title", lang=lang, title=title),
        mime_type="video/mp4" if ext in (".mp4", ".m4v") else "application/octet-stream",
        description=title,
        caption=caption,
        parse_mode="HTML",
    )


def _query_cached_media_result(
    idx: str, file_id: str, title: str, lang: str, url: str = ""
):
    """Media card from a file_id — no URLs for Telegram to fetch."""
    return types.InlineQueryResultCachedVideo(
        id=idx,
        video_file_id=file_id,
        title=t("qr_dl_title", lang=lang, title=(title or "media")[:80]),
        description=(title or "media")[:80],
        caption=_title_link(url, title, "🎬"),
        parse_mode="HTML",
    )


def _is_video_file(path: str) -> bool:
    """True for files Telegram should send as video (same set as the minter)."""
    return os.path.splitext(path)[1].lower() in (".mp4", ".m4v", ".mov", ".webm")


def _photo_rich_block(fids: list, url: str, title: str, lang: str):
    """Album block: single item as-is, a slideshow for real albums.

    `fids` holds `(file_id, is_video)` pairs — a Threads carousel can mix
    photos and videos, and rich slideshows accept both block kinds.
    """
    pairs = [item if isinstance(item, tuple) else (item, False) for item in fids]
    caption = _rich_title(url, title, "📸")

    def block_for(fid: str, is_video: bool):
        if is_video:
            return types.InputRichBlockVideo(video=types.InputMediaVideo(media=fid))
        return types.InputRichBlockPhoto(photo=types.InputMediaPhoto(media=fid))

    if len(pairs) == 1:
        fid, is_video = pairs[0]
        if is_video:
            return types.InputRichBlockVideo(
                video=types.InputMediaVideo(media=fid),
                caption=types.RichBlockCaption(text=caption),
            )
        return types.InputRichBlockPhoto(
            photo=types.InputMediaPhoto(media=fid),
            caption=types.RichBlockCaption(text=caption),
        )
    return types.InputRichBlockSlideshow(
        blocks=[block_for(fid, is_video) for fid, is_video in pairs],
        caption=types.RichBlockCaption(
            text=caption + [f"\n\n{t('qr_photo_count', lang=lang, n=len(pairs))}"]
        ),
    )


def _query_cached_photo_result(fids: list[str], title: str, lang: str, url: str = ""):
    """Instant carousel for a cached photo post (rich message as the result)."""
    title = (title or "media")[:200]
    rich = types.InputRichMessage(
        blocks=[_photo_rich_block(fids[:10], url, title, lang)]
    )
    return types.InlineQueryResultArticle(
        id="cached",
        title=t("qr_dl_title", lang=lang, title=(title or "media")[:80]),
        description=f"📸 {len(fids[:10])}",
        input_message_content=types.InputRichMessageContent(rich_message=rich),
    )


def _status_markup(lang: str) -> types.InlineKeyboardMarkup:
    """Self-explanatory placeholder keyboard for working inline results.

    Telegram only delivers `chosen_inline_result.inline_message_id` for results
    that carry an inline keyboard, so the result needs *some* button — the
    mode was already chosen in the result list, so this one does nothing.
    """
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(
            t("btn_inline_stub", lang=lang), callback_data="noop"
        )
    )
    return markup


def _extract_audio(video_path: str, title: str = "") -> str | None:
    """Extract the audio track from a downloaded video (stream copy when
    possible, re-encode fallback). The file is named after the post so the
    minted file_id doesn't surface names like `video.audio.m4a`."""
    if not video_path or not os.path.isfile(video_path):
        return None
    out = os.path.join(
        os.path.dirname(video_path),
        f"{_safe_filename(title, 'audio')}.m4a",
    )
    for args in (
        ["-y", "-i", video_path, "-vn", "-acodec", "copy", out],
        ["-y", "-i", video_path, "-vn", "-acodec", "aac", "-b:a", "192k", out],
    ):
        try:
            subprocess.run(
                ["ffmpeg", *args], check=True, capture_output=True, timeout=300
            )
            return out
        except Exception:
            continue
    access_log(f"audio extract failed: {os.path.basename(video_path)}")
    return None


def _query_working_result(
    result_id: str, url: str, lang: str, switch: bool = True, mode: str = "auto"
):
    """Instant placeholder card; swapped for the rich result later.

    The inline list shows two such cards — "Auto" (video/photo album) and
    "Audio only"; the chosen result id carries the mode (`<job>:audio`) and
    the download starts only after the pick, in that mode.

    `switch` attaches the placeholder keyboard — inline mode only. There it
    is mandatory: Telegram delivers `chosen_inline_result.inline_message_id`
    only for results that carry an inline keyboard.
    """
    audio_source = looks_like_audio(url)
    audio_card = audio_source or mode == "audio"
    return _query_article(
        "qr_working_audio" if audio_card else "qr_working",
        lang,
        detail=url[:80],
        result_id=result_id if audio_source else f"{result_id}:{mode}",
        markup=_status_markup(lang) if switch else None,
        title_key=(
            None
            if audio_source
            else ("qr_result_audio_title" if mode == "audio" else "qr_result_auto_title")
        ),
    )


def _ensure_placeholders() -> None:
    """Deprecated: rich messages replaced placeholder media. Kept harmless."""


_query_jobs: dict[str, dict] = {}  # job_id -> job (for placeholder swaps)
_inflight: dict[str, dict] = {}  # url -> job (single-flight)
_jobs_lock = threading.Lock()


def _cache_other_mode_result(url: str, lang: str, user_id: int):
    """Extra inline result: the *other* mode as a fresh download.

    The cache serves the mode a URL was delivered in (video or audio); when
    the user now wants the other one, offer a card that starts a fresh job
    in that mode. Photo albums have no counterpart — returns None.
    """
    key = _cache_key(url)
    row = db_query(
        "SELECT kind, audio_file_id, title FROM tunnel_cache WHERE url = ?",
        (key,),
        fetchone=True,
    )
    if not row or looks_like_audio(url):
        return None
    kind, audio_file_id, title = row
    if kind == "video" and audio_file_id:
        # the soundtrack is already cached — instant card, no download
        return types.InlineQueryResultCachedAudio(
            id="cached-audio",
            audio_file_id=audio_file_id,
            caption=_title_link(url, title or "", "🎵"),
            parse_mode="HTML",
        )
    if kind not in ("video", "audio"):
        return None
    job, _owner = _start_job(url)
    job["mint_chat"] = user_id
    job["src"] = "inline"
    return _query_working_result(
        job["id"], url, lang, mode="audio" if kind == "video" else "auto"
    )


def _cached_tunnel_result(url: str, lang: str, audio: bool = False):
    """Return a media card if a live cached result exists for `url`.

    `audio=True` (a guest request that asks for the soundtrack) only serves
    audio-capable rows: a plain video cache entry must not swallow the request
    — otherwise "audio <link>" would return the cached video.
    """
    key = _cache_key(url)
    row = db_query(
        "SELECT result_url, title, thumb, created_at, file_id, file_ids, kind, audio_file_id FROM tunnel_cache WHERE url = ?",
        (key,),
        fetchone=True,
    )
    if not row:
        return None
    result_url, title, thumb, created_at, file_id, file_ids, kind, audio_file_id = row
    if _partial_result_url(result_url):
        # legacy bad row from the aborted-download bug: never replay it
        db_query("DELETE FROM tunnel_cache WHERE url = ?", (key,), commit=True)
        return None
    # minted file_ids are self-sufficient and live long; URL-based results
    # expire together with the tunnel file
    ttl = cache_ttl if (file_id or file_ids or audio_file_id) else tunnel_ttl
    if time.time() - created_at >= ttl:
        return None

    if kind == "photo" and file_ids and not audio:
        access_log("cached hit (photo)")
        fids = [f for f in file_ids.split(",") if f]
        return _query_cached_photo_result(fids, title or "", lang, url)

    # minted file_ids are self-sufficient — no need for a live tunnel file
    if kind == "audio" and (file_id or audio_file_id):
        # note: InlineQueryResultCachedAudio has no title field
        access_log("cached hit (audio)")
        return types.InlineQueryResultCachedAudio(
            id="cached",
            audio_file_id=file_id or audio_file_id,
            caption=_title_link(url, title, "🎵"),
            parse_mode="HTML",
        )
    if audio:
        if audio_file_id:
            # the soundtrack of a cached video — instant card, no download
            access_log("cached hit (soundtrack)")
            return types.InlineQueryResultCachedAudio(
                id="cached",
                audio_file_id=audio_file_id,
                caption=_title_link(url, title, "🎵"),
                parse_mode="HTML",
            )
        if kind != "audio":
            return None
    if file_id:
        access_log(f"cached hit ({kind})")
        return _query_cached_media_result("cached", file_id, title or "", lang, url)

    parts = [unquote(p) for p in urlparse(result_url or "").path.split("/") if p]
    if not (
        tunnel is not None
        and len(parts) == 3
        and parts[0] == "t"
        and tunnel.alive(parts[1], parts[2])
    ):
        db_query("DELETE FROM tunnel_cache WHERE url = ?", (key,), commit=True)
        return None
    return _query_media_result("cached", result_url, title or "", thumb, lang, url)


def _start_job(url: str) -> tuple[dict, bool]:
    """Join or create a single-flight download job for `url`."""
    key = _cache_key(url)
    with _jobs_lock:
        job = _inflight.get(key)
        if job is not None:
            return job, False
        job = {
            "id": secrets.token_urlsafe(6),
            "url": url,
            "key": key,
            "mode": "auto",
            "ts": time.time(),
            "event": threading.Event(),
            "data": None,
            "error": None,
        }
        _inflight[key] = job
        _query_jobs[job["id"]] = job
        return job, True


def _run_job(
    job: dict, url: str, on_progress=None, on_route=None, on_stage=None
) -> None:
    """Download and publish `url`; stores result or error in the job.

    Callbacks live on the job dict so they can be attached late — inline mode
    learns the message id only when the user taps the result card.
    """
    if on_progress:
        job["on_progress"] = on_progress
    if on_route:
        job["on_route"] = on_route
    if on_stage:
        job["on_stage"] = on_stage

    url = canonical_url(url)

    def _cb(name, *args):
        fn = job.get(name)
        if fn:
            try:
                fn(*args)
            except Exception:
                pass

    kind = "video"
    route = "direct"
    audio_mode = job.get("mode") == "audio"
    t0 = time.time()
    try:
        # one shared queue for PM, guest and inline downloads
        gate_entry = gate.acquire(small=False)
        try:
            files: list[str] = []
            info = None
            from_ytdlp = False
            photo_only = not audio_mode and _is_photo_url(url)
            if photo_only:
                # image-only source (pixiv): yt-dlp has no extractor
                kind = "photo"
                image_files, caption_title = _fetch_images(url)
                files = image_files
                info = {"title": caption_title} if caption_title else None
            if not audio_mode and platform_for_url(url) == "threads":
                # a Threads carousel can mix photos and videos — deliver the
                # whole thing as one album instead of the plugin's single video
                token = round(time.time() * 1000)
                carousel_files, carousel_caption = _fetch_threads_carousel(
                    url, config.output_folder, token
                )
                if carousel_files:
                    kind = "photo"
                    files = carousel_files
                    info = {"title": carousel_caption} if carousel_caption else None
                elif _threads_quote_unavailable_at(url):
                    # Login-only quoted attachments are absent from the
                    # crawler page; try the authenticated web GraphQL API.
                    items, caption_title = _fetch_threads_graphql_media(url)
                    if items:
                        fallback_files = _download_threads_items(
                            items, config.output_folder, token
                        )
                        if fallback_files:
                            files = fallback_files
                            if (
                                len(fallback_files) == 1
                                and _is_video_file(fallback_files[0])
                            ):
                                kind = "video"
                            else:
                                kind = "photo"
                            info = (
                                {"title": caption_title}
                                if caption_title
                                else None
                            )
            if not files and not photo_only:
                try:

                    def _cb_route(idx, proxy):
                        _cb("on_route", idx, proxy)

                    files, info, route = _fetch_media_files(
                        url,
                        lambda *a: _cb("on_progress", *a),
                        _cb_route,
                        lambda *a: _cb("on_stage", *a),
                        max_height=_user_max_height(job.get("mint_chat")),
                        audio=audio_mode,
                    )
                    # yt-dlp results carry requested_downloads/entries; the
                    # Yandex Music path returns plain metadata (already final)
                    from_ytdlp = bool(info) and (
                        info.get("requested_downloads") is not None
                        or info.get("entries") is not None
                    )
                except Exception as e:
                    if not _is_no_video_error(e) or _is_text_only_post_error(e):
                        raise
                    # photo post (e.g. an Instagram carousel): fall back to images
                    access_log(f"no video in post, fetching images: {url}")
                    kind = "photo"
                    files, caption_title = _fetch_images(url)
                    info = {"title": caption_title} if caption_title else None
            if (
                not audio_mode
                and files
                and info
                and platform_for_url(url) == "instagram"
                and len(info.get("entries") or []) > 1
            ):
                # Instagram carousel: yt-dlp's playlist has every item (video
                # formats, photo thumbnails) — deliver it as one album
                album = _ig_carousel_files(info, files)
                if album:
                    kind = "photo"
                    files = album
                    info = {
                        **info,
                        "title": info.get("description") or info.get("title") or "",
                    }
        finally:
            gate.release(gate_entry)
        if not files:
            if from_ytdlp:
                # An aborted stream leaves only a *.part file behind (see
                # _is_partial_download) — let this raise the real reason
                # ("file too large") instead of a generic "no media".
                _get_downloaded_file(info)
            job["error"] = "no media files produced"
            return

        title = (info or {}).get("title") or ""
        thumb = (info or {}).get("thumbnail")

        if kind == "photo":
            keep = files[:10]
            for extra in files[10:]:
                if os.path.exists(extra):
                    os.remove(extra)
            job["data"] = {
                "kind": "photo",
                "paths": keep,
                "title": title,
                "thumb": thumb,
            }
            log_event(
                job.get("mint_chat"),
                job.get("src", "guest"),
                url,
                kind="photo",
                bytes_=sum(os.path.getsize(p) for p in keep if os.path.exists(p)),
                duration=time.time() - t0,
                route=route,
            )
            access_log(f"images ready {url}: x{len(keep)}")
            return

        if from_ytdlp:
            # The authoritative final path lives in requested_downloads; that
            # entry has no filepath when yt-dlp aborted the stream (e.g. the
            # max-filesize check on a resumed download) while a partial *.part
            # file is still lying in the folder. Never deliver it — same check
            # the PM path has always used.
            main_file = _get_downloaded_file(info)["filepath"]
        else:
            main_file = max(files, key=os.path.getsize)
        for extra in files:
            if extra != main_file and os.path.exists(extra):
                os.remove(extra)
        main_file, transcoded = _remux_faststart(
            main_file, lambda: _cb("on_stage", "converting")
        )
        # measure before publish(): it MOVES the file into the tunnel
        main_size = os.path.getsize(main_file) if os.path.exists(main_file) else 0
        main_kind = (
            "audio"
            if os.path.splitext(main_file)[1].lower() in AUDIO_EXTS
            else "video"
        )
        _cb("on_stage", "publishing")
        ext = os.path.splitext(main_file)[1]
        publish_name = (
            _safe_filename(title, "audio") + ext.lower()
            if main_kind == "audio"
            else f"video{ext}"
        )
        result_url = tunnel.publish(main_file, name=publish_name)
        cache_touch(url, result_url, title, thumb)
        parts = [unquote(p) for p in urlparse(result_url).path.split("/") if p]
        local_path = (
            os.path.join(tunnel.root, parts[1], parts[2]) if len(parts) == 3 else ""
        )
        job["data"] = {
            "kind": main_kind,
            "paths": [local_path],
            "title": title,
            "artist": (info or {}).get("artist")
            or (info or {}).get("creator")
            or (info or {}).get("uploader")
            or (info or {}).get("channel")
            or "",
            "thumb": thumb,
            "result_url": result_url,
        }
        if main_kind == "audio":
            # audio-first jobs already have the track — no extraction needed
            job["audio_path"] = local_path
        log_event(
            job.get("mint_chat"),
            job.get("src", "guest"),
            url,
            kind=main_kind,
            bytes_=main_size,
            duration=time.time() - t0,
            route=route,
            transcoded=transcoded,
        )
        access_log(f"tunnel published {url} -> {result_url}")
    except DownloadCancelled:
        job["error"] = "too large"
        log_event(
            job.get("mint_chat"),
            job.get("src", "guest"),
            url,
            ok=False,
            error="too large",
            duration=time.time() - t0,
            route=route,
        )
    except Exception as e:
        job["error"] = str(e)[:300]
        log_event(
            job.get("mint_chat"),
            job.get("src", "guest"),
            url,
            ok=False,
            error=str(e)[:300],
            duration=time.time() - t0,
            route=route,
        )
    finally:
        job["event"].set()
        with _jobs_lock:
            _inflight.pop(job["key"], None)


def _flood_wait(e: Exception) -> int | None:
    """Telegram's flood limit ("Too Many Requests: retry after N"), if any."""
    params = (getattr(e, "result_json", None) or {}).get("parameters") or {}
    try:
        wait = int(params.get("retry_after"))
        if wait:
            return wait
    except (TypeError, ValueError):
        pass
    m = re.search(r"retry after (\d+)", str(e), re.I)
    return int(m.group(1)) if m else None


def _edit_with_flood_retry(fn, *args, **kwargs):
    """Run a message edit, waiting out one Telegram flood window.

    The status card is edited often, so the final swap can land on "Too Many
    Requests: retry after N". Falling through to the next delivery method
    immediately just burns the same flood window and strands the card on the
    last stage — wait the limit out and retry once instead.
    """
    try:
        return fn(*args, **kwargs)
    except Exception as e:
        wait = _flood_wait(e)
        if not wait:
            raise
        access_log(f"telegram flood limit — waiting {wait}s to retry the edit")
        time.sleep(min(wait, 60) + 1)
        return fn(*args, **kwargs)


def _deliver_job(job: dict, inline_message_id: str | None, lang: str) -> None:
    """Wait for the download, then swap the placeholder message with the result.

    Videos/tracks are swapped in as a plain media message — media inside rich
    messages cannot be saved on iOS/macOS clients. Photo posts keep the rich
    slideshow (carousel) block, the only way to show an album in one message.
    """
    try:
        _deliver_job_inner(job, inline_message_id, lang)
    finally:
        _stop_status(job)


def _deliver_job_inner(job: dict, inline_message_id: str | None, lang: str) -> None:
    if not inline_message_id:
        return
    job["event"].wait(guest_deadline * 3)
    data = job["data"]
    if not data:
        _stop_status(job)
        detail = job["error"] or "download timeout"
        if detail == "too large":
            reason = t(
                "err_too_large",
                lang=lang,
                limit=round(min(max_filesize, guest_maxsize) / 1_000_000),
            )
        else:
            reason = _download_error_message(detail, lang=lang)
        try:
            bot.edit_message_text(
                f"{t('qr_failed_text', lang=lang)}\n\n"
                f"{reason}\n\n"
                f"<code>{escape(detail[:200])}</code>",
                inline_message_id=inline_message_id,
                parse_mode="HTML",
            )
        except Exception as e:
            access_log(f"edit text failed: {str(e)[:120]}")
        return

    mint_chat = job.get("mint_chat") or admin_id
    stage = job.get("on_stage")
    if stage:
        try:
            stage("uploading")
        except Exception:
            pass

    if data["kind"] == "photo":
        pairs: list[tuple[str, bool]] = []
        for path in data["paths"]:
            fid = _obtain_file_id(mint_chat, path)
            if fid:
                pairs.append((fid, _is_video_file(path)))
        if not pairs:
            _fallback_edit(job, inline_message_id, lang)
            return
        rich = types.InputRichMessage(
            blocks=[_photo_rich_block(pairs, job["url"], data.get("title") or "", lang)]
        )
        _stop_status(job)
        try:
            bot.edit_message_text(
                rich_message=rich,
                inline_message_id=inline_message_id,
                reply_markup=_no_keyboard(),
            )
            # mixed albums can't replay from the cache (the file_ids list has
            # no per-item kind); single-kind albums re-deliver as before
            if all(not is_video for _, is_video in pairs):
                db_query(
                    "INSERT OR REPLACE INTO tunnel_cache (url, result_url, title, thumb, created_at, file_ids, kind) VALUES (?, '', ?, '', ?, ?, 'photo')",
                    (
                        job["key"],
                        data.get("title") or "",
                        time.time(),
                        ",".join(fid for fid, _ in pairs),
                    ),
                    commit=True,
                )
        except Exception as e:
            access_log(f"rich photo edit failed: {str(e)[:120]}")
            _fallback_edit(job, inline_message_id, lang)
        return

    # audio mode: extract the track and deliver it instead of the video
    if data["kind"] != "photo" and job.get("mode") == "audio":
        src = data["paths"][0] if data.get("paths") else ""
        if stage:
            try:
                stage("converting")
            except Exception:
                pass
        audio_path = job.get("audio_path") or _extract_audio(
            src, data.get("title") or ""
        )
        if audio_path:
            job["audio_path"] = audio_path
            audio_params = _audio_send_params(audio_path, data)
            aid = _obtain_file_id(mint_chat, audio_path, audio_params)
            if aid:
                _stop_status(job)
                try:
                    _edit_with_flood_retry(
                        bot.edit_message_media,
                        media=types.InputMediaAudio(
                            media=aid,
                            caption=_title_link(
                                job["url"], data.get("title") or "", "🎵"
                            ),
                            parse_mode="HTML",
                            **audio_params,
                        ),
                        inline_message_id=inline_message_id,
                        reply_markup=_no_keyboard(),
                    )
                    cache_store_audio(
                        job["url"], aid, data.get("title") or ""
                    )
                    return
                except Exception as e:
                    access_log(f"audio edit failed: {str(e)[:120]}")
        # extraction/mint failed — fall through and deliver the video

    # video — or an audio-only source delivered as a track
    path = data["paths"][0] if data.get("paths") else ""
    is_audio = os.path.splitext(path)[1].lower() in AUDIO_EXTS
    media_params = _audio_send_params(path, data) if is_audio else {}
    file_id = _obtain_file_id(
        mint_chat, path, media_params if is_audio else None
    )
    if file_id:
        db_query(
            "UPDATE tunnel_cache SET file_id = ?, kind = ? WHERE url = ?",
            (file_id, "audio" if is_audio else "video", job["key"]),
            commit=True,
        )
        access_log(f"cache file_id stored ({'audio' if is_audio else 'video'})")
    else:
        access_log("file_id mint failed — cached re-delivery unavailable")
    if file_id:
        _stop_status(job)
        # Plain media message, NOT a rich video block: media inside rich
        # messages cannot be saved/downloaded on iOS and macOS clients
        # ("Скачивание недоступно"), while a regular video message saves
        # fine on every client.
        emoji = "🎵" if is_audio else "🎬"
        media_cls = types.InputMediaAudio if is_audio else types.InputMediaVideo
        media_extra = media_params if is_audio else {}
        try:
            _edit_with_flood_retry(
                bot.edit_message_media,
                media=media_cls(
                    media=file_id,
                    caption=_title_link(job["url"], data.get("title") or "", emoji),
                    parse_mode="HTML",
                    **media_extra,
                ),
                inline_message_id=inline_message_id,
                reply_markup=_no_keyboard(),
            )
            return
        except Exception as e:
            access_log(f"media swap failed: {str(e)[:120]}")
        # last resort: the rich block (prettier caption, but some clients
        # cannot save media from rich messages)
        try:
            if is_audio:
                block = types.InputRichBlockAudio(
                    audio=types.InputMediaAudio(media=file_id),
                    caption=types.RichBlockCaption(
                        text=_rich_title(job["url"], data.get("title") or "", "🎵")
                    ),
                )
            else:
                block = types.InputRichBlockVideo(
                    video=types.InputMediaVideo(media=file_id),
                    caption=types.RichBlockCaption(
                        text=_rich_title(job["url"], data.get("title") or "", "🎬")
                    ),
                )
            rich = types.InputRichMessage(blocks=[block])
            _edit_with_flood_retry(
                bot.edit_message_text,
                rich_message=rich,
                inline_message_id=inline_message_id,
                reply_markup=_no_keyboard(),
            )
            return
        except Exception as e:
            access_log(f"rich media edit failed: {str(e)[:120]}")
    _fallback_edit(job, inline_message_id, lang)


def _stop_status(job: dict) -> None:
    """Stop the live-status ticker before the final message swap."""
    tracker = job.get("tracker")
    if tracker is not None:
        tracker.stop()


def _fallback_edit(job: dict, inline_message_id: str, lang: str) -> None:
    """Media swap failed: leave a deep-link button to fetch the file in PM."""
    _stop_status(job)
    key_id = secrets.token_urlsafe(8)
    db_query(
        "INSERT OR REPLACE INTO pending_guest (key, url, created_at) VALUES (?, ?, ?)",
        (key_id, job["url"], time.time()),
        commit=True,
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton(
            t("btn_open_bot", lang=lang),
            url=f"https://t.me/{bot.user.username}?start=g_{key_id}",
        )
    )
    try:
        _edit_with_flood_retry(
            bot.edit_message_text,
            t("qr_big_text", lang=lang),
            inline_message_id=inline_message_id,
            reply_markup=markup,
        )
    except Exception as e:
        access_log(f"fallback edit failed: {str(e)[:150]}")


def _no_keyboard() -> types.InlineKeyboardMarkup:
    """Empty keyboard: editing a message with one removes the buttons."""
    return types.InlineKeyboardMarkup(row_width=1)


def _inline_progress_callbacks(
    inline_message_id: str | None,
    lang: str,
    job: dict | None = None,
):
    """Progress/route/stage callbacks that edit the placeholder card in place.

    A StatusTracker heartbeat keeps the card alive during long silences —
    stage changes appear immediately, quiet phases pulse with a spinner.
    """

    # Telegram flood-limits edits of one inline message (~30/min): progress
    # flashes are ephemeral, so the chatty ones are simply dropped
    last_edit = 0.0

    def _emit(text: str, force: bool = False) -> None:
        nonlocal last_edit
        if not inline_message_id:
            return
        now = time.time()
        if not force and now - last_edit < _INLINE_EDIT_GAP:
            return
        last_edit = now
        try:
            bot.edit_message_text(
                rich_message=types.InputRichMessage(html=escape(text)),
                inline_message_id=inline_message_id,
            )
        except Exception:
            pass

    tracker = StatusTracker(_emit, lang=lang)
    if job is not None:
        old = job.get("tracker")
        if old is not None and old is not tracker:
            old.stop()
        job["tracker"] = tracker

    def on_progress(perc, moon, bar, title):
        tracker.flash(
            t(
                "downloading_progress",
                lang=lang,
                title=(title or "video")[:80],
                moon=moon,
                bar=bar,
                perc=perc,
            )
        )

    def on_route(idx, proxy):
        # a fallback route switch is a normal status line; the next stage
        # replaces it (the initial direct attempt gets no line at all)
        if proxy:
            tracker.stage(_route_label(idx, proxy, lang))

    def on_stage(name):
        tracker.stage(t(f"stage_{name}", lang=lang))

    return on_progress, on_route, on_stage


if guest_enabled:

    @bot.guest_message_handler(func=lambda m: True)
    def guest_handler(message):
        user = getattr(message, "guest_bot_caller_user", None) or message.from_user
        set_current_lang(get_user_lang(user))
        lang = get_user_lang(user)
        query_id = getattr(message, "guest_query_id", None)
        if not query_id:
            return
        text = message.text or message.caption or ""
        wants_audio = _guest_wants_audio(text)
        wants_nocache = _wants_nocache(text)
        access_log(
            f"GUEST{'/audio' if wants_audio else ''}"
            f"{'/nocache' if wants_nocache else ''} | {user_tag(user)} | {text[:80]}"
        )
        if not is_permitted(user):
            bot.answer_guest_query(query_id, _query_article("qr_no_access", lang))
            return
        url = _extract_url(text) or _entities_url(message)
        if not url:
            # a reply to a message that contains a link also works — including
            # the bot's own result captions, where the URL is entity-only
            reply = getattr(message, "reply_to_message", None)
            if reply:
                url = _extract_url(
                    (reply.text or "") + " " + (reply.caption or "")
                ) or _entities_url(reply)
        if not url or not is_allowed_domain(url):
            bot.answer_guest_query(query_id, _query_article("qr_no_url", lang))
            return

        if wants_nocache:
            cache_drop(url)
            access_log(f"cache dropped (guest /nocache): {url}")

        cached = None
        if not wants_nocache:
            try:
                cached = _cached_tunnel_result(url, lang, audio=wants_audio)
            except Exception as e:
                # a cache-card bug must never block a fresh download
                access_log(f"cached guest result failed: {str(e)[:120]}")
                cached = None
        if cached is not None:
            log_event(
                user.id,
                "guest",
                url,
                kind="audio" if wants_audio else _cache_kind(url),
                route="cache",
            )
            try:
                bot.answer_guest_query(query_id, cached)
            except Exception as e:
                access_log(f"guest answer failed: {str(e)[:150]}")
            return

        if tunnel is None:
            bot.answer_guest_query(
                query_id,
                _query_article(
                    "qr_failed", lang, detail="tunnel is disabled (tunnel_base_url not set)"
                ),
            )
            return

        job, owner = _start_job(url)
        if owner and wants_audio:
            job["mode"] = "audio"
        job["mint_chat"] = user.id
        job["src"] = "guest"
        placeholder = _query_working_result(
            job["id"],
            url,
            lang,
            switch=False,
            mode="audio" if wants_audio else "auto",
        )
        try:
            sent = bot.answer_guest_query(query_id, placeholder)
        except Exception as e:
            access_log(f"guest answer failed: {str(e)[:150]}")
            return
        inline_message_id = getattr(sent, "inline_message_id", None)

        if owner:
            on_progress, on_route, on_stage = _inline_progress_callbacks(
                inline_message_id, lang, job
            )
            job["on_stage"] = on_stage
            threading.Thread(
                target=_run_job,
                args=(job, url, on_progress, on_route, on_stage),
                daemon=True,
            ).start()

        threading.Thread(
            target=_deliver_job, args=(job, inline_message_id, lang), daemon=True
        ).start()


if inline_enabled:

    @bot.inline_handler(func=lambda q: True)
    def inline_handler(inline_query):
        user = inline_query.from_user
        set_current_lang(get_user_lang(user))
        lang = get_user_lang(user)
        text = inline_query.query or ""
        wants_nocache = _wants_nocache(text)
        access_log(
            f"INLINE{'/nocache' if wants_nocache else ''} | "
            f"{user_tag(user)} | {text[:80]}"
        )
        if not is_permitted(user):
            bot.answer_inline_query(
                inline_query.id,
                [_query_article("qr_no_access", lang)],
                cache_time=5,
                is_personal=True,
            )
            return
        url = _extract_url(text)
        if not url or not is_allowed_domain(url):
            bot.answer_inline_query(
                inline_query.id,
                [_query_article("qr_no_url", lang)],
                cache_time=5,
                is_personal=True,
            )
            return

        cached = None
        if not wants_nocache:
            try:
                cached = _cached_tunnel_result(url, lang)
            except Exception as e:
                # a cache-card bug must never block a fresh download
                access_log(f"cached inline result failed: {str(e)[:120]}")
                cached = None
        if cached is not None:
            log_event(
                user.id, "inline", url, kind=_cache_kind(url), route="cache"
            )
            results = [cached]
            # the cache serves the mode the URL was delivered in — also offer
            # the other mode (fresh download) right in the result list
            extra = _cache_other_mode_result(url, lang, user.id)
            if extra is not None:
                results.append(extra)
        elif tunnel is None:
            results = [
                _query_article(
                    "qr_failed",
                    lang,
                    detail="tunnel is disabled (tunnel_base_url not set)",
                )
            ]
        else:
            job, _owner = _start_job(url)
            job["mint_chat"] = user.id
            job["src"] = "inline"
            # two cards: "Auto" (video or photo album) and "Audio only".
            # Nothing is downloaded until the user picks one — the chosen
            # result id carries the mode.
            results = [_query_working_result(job["id"], url, lang, mode="auto")]
            if not looks_like_audio(url):
                results.append(
                    _query_working_result(job["id"], url, lang, mode="audio")
                )
        try:
            bot.answer_inline_query(
                inline_query.id, results, cache_time=30, is_personal=True
            )
        except Exception as e:
            access_log(f"inline answer failed: {str(e)[:150]}")

    @bot.chosen_inline_handler(func=lambda r: True)
    def chosen_inline_handler(chosen):
        set_current_lang(get_user_lang(chosen.from_user))
        lang = get_user_lang(chosen.from_user)
        access_log(
            f"CHOSEN | {user_tag(chosen.from_user)} | result={chosen.result_id}"
        )
        jid, _, mode = chosen.result_id.partition(":")
        job = _query_jobs.get(jid) or _query_jobs.get(chosen.result_id)
        if not job:
            return
        if mode in ("auto", "audio"):
            job["mode"] = mode
        imid = chosen.inline_message_id
        if imid and not job["event"].is_set():
            # download still running: attach live progress to the picked card
            on_progress, on_route, on_stage = _inline_progress_callbacks(
                imid, lang, job
            )
            job["on_progress"] = on_progress
            job["on_route"] = on_route
            job["on_stage"] = on_stage
        if not job.get("started"):
            # the pick decides the mode — start the download only now
            job["started"] = True
            threading.Thread(
                target=_run_job, args=(job, job["url"]), daemon=True
            ).start()
        threading.Thread(
            target=_deliver_job, args=(job, imid, lang), daemon=True
        ).start()


def is_cookie_command(message):
    text = message.text or message.caption or ""
    return text.startswith("/cookie") or text.startswith("/cookies")


def _progress_edit(progress, message, text, **kwargs) -> None:
    """Edit the cookie-upload progress message; fall back to a plain reply."""
    try:
        bot.edit_message_text(
            text,
            chat_id=progress.chat.id,
            message_id=progress.message_id,
            **kwargs,
        )
    except Exception:
        bot.reply_to(message, text, **kwargs)


def _delete_global_cookies(message, args: list[str]) -> None:
    """`/cookies del <platform> [account_id]` — drop stale global sets."""
    if not args:
        platforms = ", ".join(global_cookie_platforms()) or "-"
        bot.reply_to(
            message,
            t("cookies_del_usage", platforms=platforms),
            parse_mode="HTML",
        )
        return
    platform = args[0].strip().lower()
    account_id = args[1].strip() if len(args) > 1 else None
    if platform not in global_cookie_platforms():
        bot.reply_to(message, t("cookies_del_none", platform=platform))
        return
    removed = delete_global_cookies(platform, account_id)
    if not removed:
        bot.reply_to(
            message, t("cookies_del_none", platform=platform, account=account_id)
        )
        return
    access_log(
        f"global-cookies delete {platform} "
        f"{'account ' + account_id if account_id else 'all sets'}: {removed}"
    )
    bot.reply_to(
        message,
        t(
            "cookies_del_done",
            platform=platform,
            count=removed,
            left=cookie_set_count(platform),
        ),
    )


@bot.message_handler(func=is_cookie_command, content_types=["document", "text"])
def handle_cookie(message):
    user_id = message.from_user.id
    is_admin = admin_id is not None and user_id == admin_id
    pending = awaiting_cookie_upload.pop(user_id, None)
    pending_add = bool(pending.get("add")) if isinstance(pending, dict) else False

    if not getattr(message, "document", None):
        # remember the mode: `/cookies add` then the file stacks a second
        # account; plain `/cookies` refreshes the stale slot
        cmd_text = (message.text or getattr(message, "caption", None) or "").strip().lower()
        parts = cmd_text.split()
        if is_admin and len(parts) >= 2 and parts[1] in (
            "del",
            "delete",
            "rm",
            "удалить",
        ):
            _delete_global_cookies(message, parts[2:])
            return
        add_mode = cmd_text.endswith(" add")
        awaiting_cookie_upload[user_id] = {"add": add_mode}
        if is_admin:
            mode_line = t(
                "cookies_mode_add" if add_mode else "cookies_mode_replace"
            )
            rows = global_cookie_summary()
            if rows:
                lines = [
                    t(
                        "cookies_global_entry_sets" if count > 1 else "cookies_global_entry",
                        platform=platform,
                        updated_at=updated_at,
                        count=count,
                        slots=slots,
                    )
                    for platform, count, slots, updated_at in rows
                ]
                bot.reply_to(
                    message,
                    t("cookies_global_header", list="\n".join(lines))
                    + "\n\n"
                    + mode_line,
                    parse_mode="HTML",
                )
            else:
                bot.reply_to(
                    message,
                    t("cookies_global_empty") + "\n\n" + mode_line,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
            return

        result = db_query(
            "SELECT 1 FROM user_cookies WHERE user_id = ?",
            (user_id,),
            fetchone=True,
        )

        if result:
            markup = types.InlineKeyboardMarkup()
            delete_btn = types.InlineKeyboardButton(
                t("btn_delete"), callback_data="delete_cookies"
            )
            markup.add(delete_btn)

            bot.reply_to(
                message,
                t("cookies_personal_present"),
                reply_markup=markup,
            )
        else:
            bot.reply_to(
                message,
                t("cookies_personal_empty"),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        return

    if message.document.file_size and message.document.file_size > max_cookie_filesize:
        size_str = (
            f"{max_cookie_filesize // 1_000_000}MB"
            if max_cookie_filesize >= 1_000_000
            else f"{max_cookie_filesize // 1000}KB"
        )
        bot.reply_to(
            message, t("cookie_file_too_large", size=size_str)
        )
        return

    progress = bot.reply_to(message, t("cookie_stage_download"))
    try:
        file_info = bot.get_file(message.document.file_id)
        if not file_info.file_path:
            _progress_edit(progress, message, t("file_info_error"))
            return
        downloaded_file = _tg_fetch_file(file_info.file_path)
    except Exception as e:
        access_log(f"cookie file fetch failed: {e!r}")
        _progress_edit(progress, message, f"❌ {e!r}"[:250])
        return
    _progress_edit(progress, message, t("cookie_stage_check"))
    if len(downloaded_file) > max_cookie_filesize:
        size_str = (
            f"{max_cookie_filesize // 1_000_000}MB"
            if max_cookie_filesize >= 1_000_000
            else f"{max_cookie_filesize // 1000}KB"
        )
        _progress_edit(progress, message, t("cookie_file_too_large", size=size_str))
        return

    if not downloaded_file:
        _progress_edit(progress, message, t("cookie_file_empty"))
        return

    try:
        cookie_data = downloaded_file.decode("utf-8")
    except UnicodeDecodeError:
        _progress_edit(progress, message, t("cookie_bad_encoding"))
        return

    if is_admin:
        groups = group_cookies_by_platform(cookie_data)
        if not groups:
            _progress_edit(
                progress,
                message,
                t("cookies_no_platforms", platforms=", ".join(PLATFORM_DOMAINS)),
            )
            return

        # `/cookies add` can come as the caption or as the earlier command
        cmd_text = (message.text or getattr(message, "caption", None) or "").strip().lower()
        add_slot = cmd_text.endswith(" add") or pending_add
        results = []
        for platform, data in groups.items():
            action = save_global_cookies(platform, data, add=add_slot)
            suffix = t(
                f"cookie_action_{action}",
                n=cookie_set_count(platform),
            )
            _progress_edit(
                progress, message, t("cookie_stage_validate", platform=platform)
            )
            if platform == "instagram":
                # no periodic test URL for the burner, but an explicit upload
                # can check the session against both Instagram API clients
                ok, detail = validate_instagram_cookies(data)
            else:
                ok, detail = validate_platform_cookies(platform)
            has_auth = bool(_cookie_names(data) & AUTH_COOKIE_NAMES)
            if detail == t("cookie_skip_no_test_url"):
                access_log(f"global-cookies update {platform}: skip validation")
                results.append(t("cookie_line_skipped", platform=platform) + suffix)
            elif ok and not has_auth:
                access_log(f"global-cookies update {platform}: WARN no auth cookies")
                results.append(t("cookie_line_noauth", platform=platform) + suffix)
            elif ok:
                access_log(f"global-cookies update {platform}: OK")
                results.append(t("cookie_line_ok", platform=platform) + suffix)
            else:
                access_log(f"global-cookies update {platform}: FAIL {detail}")
                results.append(
                    t(
                        "cookie_line_fail",
                        platform=platform,
                        detail=escape(detail[:220]),
                    )
                    + suffix
                )
        _progress_edit(
            progress,
            message,
            t("cookies_global_updated", results="\n".join(results)),
            parse_mode="HTML",
        )
        return

    filtered_cookie_data = filter_cookies_by_domain(cookie_data)

    encrypted_data = encrypt_cookie(filtered_cookie_data)

    db_query(
        "INSERT OR REPLACE INTO user_cookies (user_id, cookie_data) VALUES (?, ?)",
        (user_id, encrypted_data),
        commit=True,
    )
    _progress_edit(progress, message, t("cookies_saved_personal"))
    access_log(f"personal-cookies update | {user_tag(message.from_user)}")


@bot.callback_query_handler(func=lambda call: True)
def callback(call):
    if call.data and call.data.startswith("settings:"):
        is_admin_call = admin_id is not None and call.from_user.id == admin_id
        if not is_admin_call:
            bot.answer_callback_query(call.id, t("not_allowed"))
            return
        period = call.data.split(":", 1)[1]
        if period not in ("off", "1d", "7d", "30d"):
            bot.answer_callback_query(call.id, t("not_allowed"))
            return
        db_query(
            "INSERT OR REPLACE INTO bot_kv (key, value) VALUES ('stats_report_interval', ?)",
            (period,),
            commit=True,
        )
        access_log(f"SETTINGS | auto-report -> {period} | {user_tag(call.from_user)}")
        bot.edit_message_text(
            t("settings_report_hint"),
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=_settings_markup(),
        )
        bot.answer_callback_query(call.id, t("settings_saved", period=period))
        return

    if call.data == "noop":
        # placeholder button: Telegram needs a keyboard on inline results
        lang = get_user_lang(call.from_user)
        bot.answer_callback_query(call.id, t("cb_inline_stub", lang=lang))
        return

    if call.data and call.data.startswith("lang:"):
        lang = call.data.split(":", 1)[1]
        if lang not in STRINGS:
            bot.answer_callback_query(call.id, "Unknown language")
            return
        now = datetime.datetime.now().isoformat(timespec="seconds")
        db_query(
            "UPDATE access_users SET language = ? WHERE user_id = ?",
            (lang, call.from_user.id),
            commit=True,
        )
        if get_access_status(call.from_user.id) is None:
            db_query(
                "INSERT INTO access_users (user_id, language, status, first_seen, last_seen) VALUES (?, ?, 'pending', ?, ?)",
                (call.from_user.id, lang, now, now),
                commit=True,
            )
        _lang_cache[call.from_user.id] = lang
        set_current_lang(lang)
        bot.answer_callback_query(call.id, t("lang_saved"))
        return

    if call.data and call.data.startswith("access:"):
        if not (admin_id and call.from_user.id == admin_id):
            bot.answer_callback_query(call.id, t("cb_admin_only"))
            return
        _, action, uid = call.data.split(":")
        target_id = int(uid)
        if action == "allow":
            db_query(
                "UPDATE access_users SET status = 'allowed' WHERE user_id = ?",
                (target_id,),
                commit=True,
            )
            access_log(f"ACCESS GRANTED by admin | id={target_id}")
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=f"{call.message.text}{t('access_granted_edit', time=f'{datetime.datetime.now():%Y-%m-%d %H:%M}')}",
                parse_mode="HTML",
            )
            try:
                bot.send_message(
                    target_id, t("notify_granted", lang=_lang_of(target_id))
                )
            except Exception:
                pass
            bot.answer_callback_query(call.id, t("toast_granted"))
        elif action == "ban":
            db_query(
                "UPDATE access_users SET status = 'banned' WHERE user_id = ?",
                (target_id,),
                commit=True,
            )
            access_log(f"ACCESS DENIED by admin | id={target_id}")
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=f"{call.message.text}{t('access_banned_edit', time=f'{datetime.datetime.now():%Y-%m-%d %H:%M}')}",
                parse_mode="HTML",
            )
            try:
                bot.send_message(
                    target_id, t("notify_banned", lang=_lang_of(target_id))
                )
            except Exception:
                pass
            bot.answer_callback_query(call.id, t("toast_banned"))
        return

    if not is_permitted(call.from_user):
        bot.answer_callback_query(call.id, t("cb_no_access"))
        return

    if call.data == "delete_cookies":
        user_id = call.from_user.id
        db_query(
            "DELETE FROM user_cookies WHERE user_id = ?",
            (user_id,),
            commit=True,
        )

        if call.message.text:
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=t("cookies_deleted"),
                reply_markup=None,
            )
        else:
            bot.edit_message_caption(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                caption=t("cookies_deleted"),
                reply_markup=None,
            )
        bot.answer_callback_query(call.id, t("toast_cookies_deleted"))
    elif call.message.reply_to_message:
        if call.from_user.id == call.message.reply_to_message.from_user.id:
            url = get_text(call.message.reply_to_message)
            with format_lock:
                format_id = _format_registry.get(call.data)
            if not format_id:
                bot.answer_callback_query(call.id, t("cb_format_unavailable"))
                return
            bot.delete_message(call.message.chat.id, call.message.message_id)
            enqueue_download(
                call.message.reply_to_message, url, format_id=f"{format_id}+bestaudio"
            )
        else:
            bot.answer_callback_query(call.id, t("cb_not_yours"))


@bot.message_handler(
    func=lambda m: True,
    content_types=[
        "text",
        "photo",
        "audio",
        "video",
        "document",
    ],
)
def handle_private_messages(message: types.Message):
    text = (
        message.text if message.text else message.caption if message.caption else None
    )

    if message.chat.type == "private":
        assert message.from_user is not None, "Error: message.from_user is None"

        if message.document and not _extract_url(text or ""):
            if (
                (admin_id and message.from_user.id == admin_id)
                or message.from_user.id in awaiting_cookie_upload
            ):
                handle_cookie(message)
                return
            bot.reply_to(message, t("cookie_hint"), parse_mode="HTML")
            return

        if not _extract_url(text or "") and message.reply_to_message:
            # a reply to a message with a link processes that link
            reply = message.reply_to_message
            text = (reply.text or reply.caption or "") or text

        should_forward = (
            forward_to is not None and message.from_user.id in forward_permissions
        )
        log(message, text or "<no text>", "video")
        enqueue_download(message, text, forward=should_forward)
        return


def _start_download_workers() -> None:
    for i in range(max_global_concurrent_downloads):
        worker = threading.Thread(
            target=_download_worker,
            name=f"download-worker-{i + 1}",
            daemon=True,
        )
        worker.start()


BOT_COMMANDS = [
    {"command": "start", "description": t("cmd_start")},
    {"command": "help", "description": t("cmd_help")},
    {"command": "sites", "description": t("cmd_sites")},
    {"command": "lang", "description": t("cmd_lang")},
    {"command": "download", "description": t("cmd_download")},
    {"command": "nocache", "description": t("cmd_nocache")},
    {"command": "audio", "description": t("cmd_audio")},
    {"command": "gif", "description": t("cmd_gif")},
    {"command": "image", "description": t("cmd_image")},
    {"command": "custom", "description": t("cmd_custom")},
    {"command": "cookies", "description": t("cmd_cookies")},
    {"command": "queue", "description": t("cmd_queue")},
]

COMMAND_SCOPES = [
    {"type": "default"},
    {"type": "all_private_chats"},
    {"type": "all_group_chats"},
    {"type": "all_chat_administrators"},
]


def _bot_api(method: str, **payload: Any) -> Any:
    response = requests.post(
        apihelper.API_URL.format(config.token, method),
        json=payload,
        timeout=15,
    )
    data = response.json()
    if not data.get("ok"):
        raise RuntimeError(f"{method} failed: {data.get('description')}")
    return data["result"]


def register_commands() -> None:
    # Commands set at a narrower scope override the default one, so clear and
    # set every scope explicitly, then read the result back to verify it.
    for scope in COMMAND_SCOPES:
        try:
            _bot_api("deleteMyCommands", scope=scope)
            _bot_api("setMyCommands", commands=BOT_COMMANDS, scope=scope)
            registered = _bot_api("getMyCommands", scope=scope)
            print(f"registered {len(registered)} commands for scope {scope['type']}")
        except Exception as e:
            print(f"failed to register commands for scope {scope['type']}: {e}")


def _wrap_handlers_with_lang() -> None:
    """Set the thread-local language from the event's user before each handler."""

    def wrap(func):
        @functools.wraps(func)
        def inner(event, *args, **kwargs):
            user = getattr(event, "from_user", None)
            set_current_lang(get_user_lang(user) if user else default_lang())
            return func(event, *args, **kwargs)

        return inner

    handlers = (
        list(bot.message_handlers)
        + list(bot.callback_query_handlers)
        + list(getattr(bot, "inline_query_handlers", []))
        + list(getattr(bot, "chosen_inline_result_handlers", []))
        + list(getattr(bot, "guest_message_handlers", []))
    )
    for handler in handlers:
        func = getattr(handler, "function", None)
        if func is not None:
            handler.function = wrap(func)
        elif isinstance(handler, dict) and handler.get("function"):
            handler["function"] = wrap(handler["function"])


def run() -> None:
    """Start the bot. Runs only when main.py is executed as a script —
    importing the module (tests, tooling) must have no side effects."""
    global tunnel

    if tunnel_base_url:
        tunnel = FileTunnel(
            # persistent volume: published files must survive container restarts
            tunnel_dir or os.path.join(data_dir or config.output_folder, "tunnel"),
            tunnel_base_url,
            tunnel_ttl,
        )
        start_tunnel_server(tunnel, "0.0.0.0", tunnel_port)
        access_log(f"tunnel listening on :{tunnel_port} -> {tunnel_base_url}")

    reset_languages_to_default()
    _wrap_handlers_with_lang()
    register_commands()
    _start_download_workers()
    threading.Thread(target=_cookie_watchdog, name="cookie-watchdog", daemon=True).start()
    threading.Thread(target=_stats_report_loop, name="stats-report", daemon=True).start()
    # clean up leftovers from previous runs
    for leftover in os.listdir(config.output_folder):
        try:
            os.remove(os.path.join(config.output_folder, leftover))
        except OSError:
            pass
    access_log(
        f"bot started | admin_id={admin_id} | lang={default_lang()} | "
        f"api={api_base_url or 'api.telegram.org'}"
    )
    print(f"ready as @{bot.user.username}")
    bot.infinity_polling()


if __name__ == "__main__":
    run()
