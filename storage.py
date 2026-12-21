"""Data layer: SQLite (db_query), access control, cookies, delivery cache."""

import base64
import datetime
import hashlib
import os
import re
import sqlite3
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse


from cryptography.fernet import Fernet

import config
from settings import access_log_path, allowed_domains, db_path


key = hashlib.sha256(config.secret_key.encode()).digest()

cipher = Fernet(base64.urlsafe_b64encode(key))


def init_db() -> None:
    if os.path.isdir(db_path):
        raise SystemExit(
            f"ERROR: '{db_path}' is a directory, not a file. "
            "Please check your Docker volume configuration."
        )
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_cookies (
                user_id INTEGER PRIMARY KEY,
                cookie_data TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS access_users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                first_seen TEXT,
                last_seen TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS global_cookies (
                platform TEXT PRIMARY KEY,
                cookie_data TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS cookie_pool (
                platform TEXT NOT NULL,
                slot TEXT NOT NULL,
                cookie_data TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (platform, slot)
            )
        """)
        if not cursor.execute("SELECT 1 FROM cookie_pool LIMIT 1").fetchone():
            # migration: single-set global_cookies → cookie pool (burner
            # accounts are rotated; one slot per account id)
            for platform, cookie_data in cursor.execute(
                "SELECT platform, cookie_data FROM global_cookies"
            ).fetchall():
                try:
                    slot = _cookie_slot(decrypt_cookie(cookie_data))
                except Exception:
                    slot = "default"
                cursor.execute(
                    "INSERT OR REPLACE INTO cookie_pool "
                    "(platform, slot, cookie_data, updated_at) VALUES (?, ?, ?, ?)",
                    (
                        platform,
                        slot,
                        cookie_data,
                        datetime.datetime.now().isoformat(timespec="seconds"),
                    ),
                )
        try:
            # migration for DBs created before per-user language support
            cursor.execute("ALTER TABLE access_users ADD COLUMN language TEXT")
        except sqlite3.OperationalError:
            pass
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS tunnel_cache (
                url TEXT PRIMARY KEY,
                result_url TEXT NOT NULL,
                title TEXT,
                thumb TEXT,
                created_at REAL NOT NULL
            )
        """)
        try:
            # migration: file_id lets results be served without media URLs
            cursor.execute("ALTER TABLE tunnel_cache ADD COLUMN file_id TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            # migration: photo carousels cache all file_ids + media kind
            cursor.execute("ALTER TABLE tunnel_cache ADD COLUMN file_ids TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            cursor.execute("ALTER TABLE tunnel_cache ADD COLUMN kind TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            # migration: audio tracks are cached next to the video, not over it
            cursor.execute("ALTER TABLE tunnel_cache ADD COLUMN audio_file_id TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            # legacy rows stored the audio file_id over the video one
            cursor.execute(
                "UPDATE tunnel_cache SET audio_file_id = file_id, file_id = NULL, kind = NULL WHERE kind = 'audio'"
            )
        except sqlite3.OperationalError:
            pass
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pending_guest (
                key TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                created_at REAL NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS stats_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                user_id INTEGER,
                chat_id INTEGER,
                mode TEXT,
                url TEXT,
                domain TEXT,
                kind TEXT,
                bytes INTEGER DEFAULT 0,
                duration REAL DEFAULT 0,
                route TEXT,
                ok INTEGER DEFAULT 1,
                error TEXT
            )
        """)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_stats_ts ON stats_events(ts)"
        )
        try:
            # migration: count of compatibility transcodes (stats)
            cursor.execute(
                "ALTER TABLE stats_events ADD COLUMN transcoded INTEGER DEFAULT 0"
            )
        except sqlite3.OperationalError:
            pass
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS bot_kv (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        conn.commit()
    finally:
        conn.close()


def db_query(
    query: str, params: tuple = (), fetchone: bool = False, commit: bool = False
) -> Any:
    """Execute a sqlite query safely in a thread-safe manner."""
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        if commit:
            conn.commit()
        if fetchone:
            return cursor.fetchone()
        return cursor.fetchall()
    finally:
        conn.close()


PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
    "instagram": ("instagram.com",),
    "tiktok": ("tiktok.com",),
    "twitter": ("twitter.com", "x.com"),
    "threads": ("threads.net", "threads.com"),
    "pinterest": ("pinterest.com", "pin.it"),
    "vk": ("vk.com", "vkvideo.ru", "vk.ru"),
    "bsky": ("bsky.app",),
    "facebook": ("facebook.com", "fb.com", "fb.watch"),
    "twitch": ("twitch.tv",),
    "reddit": ("reddit.com", "redd.it", "v.redd.it"),
    "vimeo": ("vimeo.com",),
    "dailymotion": ("dailymotion.com", "dai.ly"),
    "okru": ("ok.ru", "odnoklassniki.ru"),
    "rutube": ("rutube.ru",),
    "soundcloud": ("soundcloud.com",),
    "streamable": ("streamable.com",),
    "mailru": ("mail.ru",),
    "bandcamp": ("bandcamp.com",),
    "mixcloud": ("mixcloud.com",),
    "audiomack": ("audiomack.com",),
    "hearthis": ("hearthis.at",),
    "yandex": ("yandex.ru", "ya.ru", "yandex.com"),
    "pixiv": ("pixiv.net",),
}


# Embed-fixer / mirror hosts that users paste instead of the original post
# link. They are what Discord/Telegram link-unfurl bots hand out: some 302 to
# the source, some only serve an embed page yt-dlp and gallery-dl cannot read.
# Map them back to the real platform host; path and query are kept untouched,
# so `fixupx.com/<user>/status/<id>` becomes `x.com/<user>/status/<id>`.
ALTERNATE_HOSTS: dict[str, str] = {
    "fixupx.com": "x.com",
    "fxtwitter.com": "x.com",
    "vxtwitter.com": "x.com",
    "twittpr.com": "x.com",
    "kkinstagram.com": "instagram.com",
    "eeinstagram.com": "instagram.com",
    "vxtiktok.com": "tiktok.com",
    "rxddit.com": "reddit.com",
    "fxbsky.app": "bsky.app",
    "phixiv.net": "pixiv.net",
}


def alternate_platform_url(url: str) -> str:
    """Rewrite a known embed-fixer/mirror host to the real platform host."""
    if not url:
        return url
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    host = parsed.netloc.lower()
    if not host:
        return url
    port = ""
    if ":" in host:
        host, _, port = host.partition(":")
    bare = host[4:] if host.startswith("www.") else host
    target = ALTERNATE_HOSTS.get(bare)
    if not target:
        return url
    new_host = f"{target}:{port}" if port else target
    return parsed._replace(netloc=new_host).geturl()


def access_log(text: str) -> None:
    """Append a line to the human-readable access log and stdout."""
    line = f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | {text}"
    print(line)
    try:
        with open(access_log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def user_tag(user) -> str:
    name = " ".join(p for p in [user.first_name, user.last_name] if p)
    return f"id={user.id} | @{user.username or '-'} | {name or '-'}"


def get_access_status(user_id: int) -> str | None:
    row = db_query(
        "SELECT status FROM access_users WHERE user_id = ?", (user_id,), fetchone=True
    )
    return row[0] if row else None


def ensure_access_user(user) -> tuple[str, bool]:
    """Register/refresh a user in access_users. Returns (status, is_new)."""
    now = datetime.datetime.now().isoformat(timespec="seconds")
    row = db_query(
        "SELECT status FROM access_users WHERE user_id = ?", (user.id,), fetchone=True
    )
    if row:
        db_query(
            "UPDATE access_users SET username = ?, first_name = ?, last_name = ?, last_seen = ? WHERE user_id = ?",
            (user.username, user.first_name, user.last_name, now, user.id),
            commit=True,
        )
        return row[0], False
    db_query(
        "INSERT INTO access_users (user_id, username, first_name, last_name, status, first_seen, last_seen) VALUES (?, ?, ?, ?, 'pending', ?, ?)",
        (user.id, user.username, user.first_name, user.last_name, now, now),
        commit=True,
    )
    return "pending", True


def _domain_matches(domain: str, base: str) -> bool:
    return domain == base or domain.endswith("." + base)


AUTH_COOKIE_NAMES = {
    "sid",
    "hsid",
    "ssid",
    "apisid",
    "sapisid",
    "__secure-1psid",
    "login_info",
    "sessionid",
    "auth_token",
    "remixsid",
    "ds_user_id",
    # facebook
    "c_user",
    "xs",
    "datr",
    "fr",
    # twitch / reddit / soundcloud / ok.ru / mail.ru sessions
    "auth-token",
    "twilight-user",
    "reddit_session",
    "token_v2",
    "oauth_token",
    "authcode",
    "sessid",
    "mpop",
    # yandex (music / disk) — session_id lives on the apex .yandex.ru domain.
    # All names are lowercase: _cookie_names() normalizes before comparing.
    "session_id",
    "yandex_login",
}


def _cookie_names(cookie_data: str) -> set[str]:
    """Cookie names contained in a Netscape cookies file."""
    names = set()
    for line in cookie_data.splitlines():
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            names.add(parts[5].lower())
    return names


def platform_for_url(url: str) -> str | None:
    url = alternate_platform_url(url)
    try:
        domain = urlparse(url).netloc.lower().split(":")[0]
    except ValueError:
        return None
    if domain.startswith("www."):
        domain = domain[4:]
    for platform, domains in PLATFORM_DOMAINS.items():
        if any(_domain_matches(domain, d) for d in domains):
            return platform
    return None


def normalize_cookie_expiries(cookie_data: str) -> str:
    """Convert Chromium/WebView microsecond expiry stamps to Unix seconds.

    YTDLnis exports WebView cookies with `expires` copied from Chromium's
    internal clock (microseconds since 1601) instead of Netscape's Unix
    seconds. Python's cookiejar tolerates the huge values, but normalizing
    keeps stored cookie files portable across download tools.
    """
    out: list[str] = []
    for line in cookie_data.splitlines():
        prefix = ""
        body = line
        if body.startswith("#HttpOnly_"):
            prefix = "#HttpOnly_"
            body = body[len(prefix):]
        elif not body.strip() or body.startswith("#"):
            out.append(line)
            continue
        parts = body.split("\t")
        if len(parts) >= 7:
            try:
                expires = int(parts[4])
            except ValueError:
                expires = None
            if expires is not None and expires > 10**12:
                unix = expires // 1_000_000 - 11_644_473_600
                parts[4] = str(max(unix, 0))
                out.append(prefix + "\t".join(parts))
                continue
        out.append(line)
    return "\n".join(out)


def group_cookies_by_platform(cookie_data: str) -> dict[str, str]:
    """Split a Netscape cookies.txt into per-platform cookie files.

    Note: HttpOnly cookies are stored as `#HttpOnly_<domain>...` lines — those
    are real cookies (auth ones, usually) and must be kept, only true comments
    are dropped.
    """
    cookie_data = normalize_cookie_expiries(cookie_data)
    headers: list[str] = []
    groups: dict[str, list[str]] = {}
    for line in cookie_data.splitlines():
        if not line.strip():
            continue
        raw = line
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            headers.append(raw)
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain = parts[0].lstrip(".")
        for platform, domains in PLATFORM_DOMAINS.items():
            if any(_domain_matches(domain, d) for d in domains):
                groups.setdefault(platform, []).append(raw)
                break
    return {p: "\n".join(headers + lines) for p, lines in groups.items()}


_ACCOUNT_COOKIE_NAMES = ("ds_user_id", "c_user")

# round-robin cursor over multiple cookie sets per platform
_cookie_rotation: dict[str, int] = {}
_rotation_lock = threading.Lock()


def _cookie_slot(cookie_data: str) -> str:
    """Stable account key for the cookie pool.

    Instagram (`ds_user_id`) and Facebook (`c_user`) carry the account id in a
    cookie value, so re-uploading the same account replaces its set while a
    different account becomes a new slot the bot alternates with. Platforms
    without such a cookie keep a single slot (as before).
    """
    for line in cookie_data.splitlines():
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7 and parts[5] in _ACCOUNT_COOKIE_NAMES:
            return f"{parts[5]}:{parts[6]}"
    return "default"


def save_global_cookies(platform: str, cookie_data: str, add: bool = False) -> str:
    """Store a cookie set for `platform`, keyed by the account id.

    The usual case is refreshing expired credentials: an upload of a
    *different* account replaces the least recently updated slot (the stale
    one leftovers) unless `add=True` (`/cookies add`) explicitly stacks
    another burner account for rotation. The same account always replaces
    its own slot.

    Returns the action taken: "refreshed" | "added" | "replaced".
    """
    data = encrypt_cookie(cookie_data)
    updated = datetime.datetime.now().isoformat(timespec="seconds")
    slot = _cookie_slot(cookie_data)
    slots = [
        row[0]
        for row in db_query(
            "SELECT slot FROM cookie_pool WHERE platform = ? "
            "ORDER BY updated_at, slot",
            (platform,),
        )
    ]
    action = "refreshed"
    if slot not in slots:
        if not add and slots:
            db_query(
                "DELETE FROM cookie_pool WHERE platform = ? AND slot = ?",
                (platform, slots[0]),
                commit=True,
            )
            action = "replaced"
        else:
            action = "added"
    db_query(
        "INSERT OR REPLACE INTO cookie_pool (platform, slot, cookie_data, updated_at) "
        "VALUES (?, ?, ?, ?)",
        (platform, slot, data, updated),
        commit=True,
    )
    # keep the legacy single-set table in sync (rollback / older tooling)
    db_query(
        "INSERT OR REPLACE INTO global_cookies (platform, cookie_data, updated_at) VALUES (?, ?, ?)",
        (platform, data, updated),
        commit=True,
    )
    return action


def delete_global_cookies(platform: str, account_id: str | None = None) -> int:
    """Remove global cookie sets for a platform (or one account id).

    `account_id` matches the slot suffix shown in the admin listing
    (`ds_user_id:123` / `c_user:123` → `123`). Returns the number of sets
    deleted; the legacy single-set table is kept in sync with what's left.
    """
    rows = db_query(
        "SELECT slot FROM cookie_pool WHERE platform = ?", (platform,)
    )
    targets = [
        slot
        for slot in (row[0] for row in rows)
        if account_id is None or slot.split(":", 1)[-1] == account_id
    ]
    for slot in targets:
        db_query(
            "DELETE FROM cookie_pool WHERE platform = ? AND slot = ?",
            (platform, slot),
            commit=True,
        )
    row = db_query(
        "SELECT cookie_data FROM cookie_pool WHERE platform = ? "
        "ORDER BY updated_at DESC LIMIT 1",
        (platform,),
        fetchone=True,
    )
    if row:
        db_query(
            "INSERT OR REPLACE INTO global_cookies "
            "(platform, cookie_data, updated_at) VALUES (?, ?, ?)",
            (
                platform,
                row[0],
                datetime.datetime.now().isoformat(timespec="seconds"),
            ),
            commit=True,
        )
    else:
        db_query(
            "DELETE FROM global_cookies WHERE platform = ?",
            (platform,),
            commit=True,
        )
    return len(targets)


def cookie_set_count(platform: str) -> int:
    row = db_query(
        "SELECT COUNT(*) FROM cookie_pool WHERE platform = ?",
        (platform,),
        fetchone=True,
    )
    return row[0] if row else 0


def global_cookie_platforms() -> list[str]:
    return [
        row[0]
        for row in db_query(
            "SELECT DISTINCT platform FROM cookie_pool ORDER BY platform"
        )
    ]


def global_cookie_summary() -> list[tuple[str, int, str, str]]:
    """(platform, sets, slots with dates, latest update) for the admin listing."""
    rows = db_query(
        "SELECT platform, slot, updated_at FROM cookie_pool ORDER BY platform, slot"
    )
    grouped: dict[str, dict] = {}
    for platform, slot, updated in rows:
        g = grouped.setdefault(platform, {"slots": [], "updated": ""})
        g["slots"].append((slot.split(":", 1)[-1], updated))
        g["updated"] = max(g["updated"], updated)
    return [
        (
            platform,
            len(g["slots"]),
            ", ".join(f"{sid} ({stamp[:10]})" for sid, stamp in g["slots"]),
            g["updated"],
        )
        for platform, g in grouped.items()
    ]


def get_global_cookie_file(platform: str, dest: str) -> bool:
    """Write one of the platform's cookie sets; rotate round-robin.

    Burner accounts are rotated so load is spread across them and the loss
    of one account doesn't take the platform down.
    """
    rows = db_query(
        "SELECT cookie_data FROM cookie_pool WHERE platform = ? ORDER BY slot",
        (platform,),
    )
    if not rows:
        return False
    with _rotation_lock:
        index = _cookie_rotation.get(platform, 0) % len(rows)
        _cookie_rotation[platform] = index + 1
    with open(dest, "w", encoding="utf-8") as f:
        f.write(decrypt_cookie(rows[index][0]))
    return True


def encrypt_cookie(cookie_data: str) -> str:
    """Encrypt cookie data using the secret key."""
    return cipher.encrypt(cookie_data.encode()).decode()


def decrypt_cookie(encrypted_data: str) -> str:
    """Decrypt cookie data using the secret key."""
    return cipher.decrypt(encrypted_data.encode()).decode()


def filter_cookies_by_domain(cookie_data: str) -> str:
    lines = normalize_cookie_expiries(cookie_data).split("\n")
    filtered_lines = []

    all_allowed = set(allowed_domains)
    allowed_img = getattr(config, "allowed_image_domains", None)
    if allowed_img:
        all_allowed.update(allowed_img)

    for line in lines:
        if line.startswith("#") or not line.strip():
            filtered_lines.append(line)
            continue

        parts = line.split("\t")
        if len(parts) < 7:
            continue

        domain = parts[0].lstrip(".")

        is_allowed = False
        for allowed_domain in all_allowed:
            if domain == allowed_domain or domain.endswith("." + allowed_domain):
                is_allowed = True
                break

        if is_allowed:
            filtered_lines.append(line)

    return "\n".join(filtered_lines)


_YT_ID_RE = re.compile(
    r"(?:youtube\.com/(?:shorts/|watch\?v=|embed/|live/|v/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{6,})"
)


_TRACKING_PARAMS = ("utm_", "si=", "fbclid", "igsh", "ref", "spm", "feature=", "mibextid")


_QUERYLESS_HOSTS = (
    "instagram.com",
    "tiktok.com",
    "threads.net",
    "threads.com",
    "twitter.com",
    "x.com",
    "pinterest.com",
    "pin.it",
    "vk.com",
    "vkvideo.ru",
    "vk.ru",
)


def _share_redirect_params(host: str, path: str) -> tuple[str, ...]:
    """Query parameters carrying the target URL for known share wrappers."""
    labels = host.split(".")
    is_google = labels[0] == "google" or (
        labels[0] == "www" and len(labels) > 1 and labels[1] == "google"
    )
    if is_google and path == "/url":
        return ("url", "q")
    if host in {"l.facebook.com", "lm.facebook.com"} and path == "/l.php":
        return ("u",)
    if path == "/away.php" and (
        _domain_matches(host, "vk.com") or _domain_matches(host, "vk.ru")
    ):
        return ("to",)
    if path == "/redirect" and _domain_matches(host, "youtube.com"):
        return ("q", "url")
    return ()


def unwrap_redirect_url(url: str) -> str:
    """Replace a known share/redirect wrapper with the URL it points at.

    Google's `google.*/url?url=...` (image/share links), Facebook's
    `l.facebook.com/l.php?u=...`, VK's `away.php?to=...` and YouTube's own
    `/redirect?q=...` keep the real target in a query parameter, so no
    network request is needed. Only http(s) targets are accepted and
    self-references are ignored; nested wrappers are unwrapped a few levels.
    """
    current = url
    for _ in range(3):
        if not current:
            return current
        try:
            parsed = urlparse(current)
        except ValueError:
            return current
        host = parsed.netloc.lower()
        if ":" in host:
            host = host.split(":")[0]
        params = _share_redirect_params(host, parsed.path)
        if not params:
            return current
        query = parse_qs(parsed.query)
        target = None
        for name in params:
            values = query.get(name)
            if not values:
                continue
            candidate = values[0].strip()
            if not candidate.lower().startswith(("http://", "https://")):
                continue
            try:
                candidate_parsed = urlparse(candidate)
            except ValueError:
                continue
            candidate_host = candidate_parsed.netloc.lower().split(":")[0]
            if not candidate_host:
                continue
            if candidate_host == host and candidate_parsed.path == parsed.path:
                continue  # self-reference loop
            target = candidate
            break
        if target is None:
            return current
        current = target
    return current


def canonical_url(url: str) -> str:
    """URL without tracking noise — share links normalize to the same target.

    Same normalization `_cache_key` uses, but kept as a real URL for
    downloads, captions and logs.
    """
    if not url:
        return url
    url = unwrap_redirect_url(url)
    url = alternate_platform_url(url)
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    host = parsed.netloc.lower()
    if any(_domain_matches(host, h) for h in _QUERYLESS_HOSTS):
        query = ""
    else:
        query = "&".join(
            p for p in parsed.query.split("&") if p and not p.startswith(_TRACKING_PARAMS)
        )
    return parsed._replace(netloc=host, query=query, fragment="").geturl()


def _cache_key(url: str) -> str:
    """Canonical cache key: YouTube by video id, others without tracking noise."""
    url = unwrap_redirect_url(url)
    url = alternate_platform_url(url)
    m = _YT_ID_RE.search(url)
    if m:
        return f"youtube:{m.group(1)}"
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    key = f"{host}{parsed.path.rstrip('/')}"
    if any(_domain_matches(host, h) for h in _QUERYLESS_HOSTS):
        return key
    query = "&".join(
        p
        for p in parsed.query.split("&")
        if p and not p.startswith(_TRACKING_PARAMS)
    )
    return f"{key}?{query}" if query else key


def _cache_kind(url: str) -> str:
    row = db_query(
        "SELECT kind FROM tunnel_cache WHERE url = ?", (_cache_key(url),), fetchone=True
    )
    return row[0] if row and row[0] else "video"


def cache_drop(url: str) -> None:
    """Forget a cached delivery (an explicit /nocache re-download)."""
    db_query(
        "DELETE FROM tunnel_cache WHERE url = ?",
        (_cache_key(url),),
        commit=True,
    )


def cache_touch(url: str, result_url: str, title: str, thumb: str) -> None:
    """Store/refresh a published result URL. Never wipes minted file_ids."""
    key = _cache_key(url)
    db_query(
        "INSERT INTO tunnel_cache (url, result_url, title, thumb, created_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(url) DO UPDATE SET result_url = excluded.result_url, "
        "title = excluded.title, thumb = excluded.thumb, "
        "created_at = excluded.created_at",
        (key, result_url, title, thumb, time.time()),
        commit=True,
    )


def _cache_store(
    url: str, kind: str, file_id: str = "", file_ids: str = "", title: str = ""
) -> None:
    """Remember delivered media file_ids so repeats skip the download.

    `title` (post caption) is stored too so cache-hit deliveries don't lose
    the caption; an empty title never overwrites an existing one.
    """
    key = _cache_key(url)
    row = db_query("SELECT 1 FROM tunnel_cache WHERE url = ?", (key,), fetchone=True)
    if row:
        db_query(
            "UPDATE tunnel_cache SET file_id = ?, file_ids = ?, kind = ?, "
            "title = COALESCE(NULLIF(?, ''), title) WHERE url = ?",
            (file_id or None, file_ids or None, kind, title, key),
            commit=True,
        )
    else:
        db_query(
            "INSERT INTO tunnel_cache (url, result_url, title, thumb, created_at, file_id, file_ids, kind) VALUES (?, '', ?, '', ?, ?, ?, ?)",
            (key, title, time.time(), file_id or None, file_ids or None, kind),
            commit=True,
        )


def cache_store_audio(url: str, file_id: str, title: str = "") -> None:
    """Remember an audio delivery without clobbering a cached video.

    A row's primary mode stays in `file_id`/`kind` (the video or an
    audio-only source); the soundtrack extracted for `/audio` goes to
    `audio_file_id`, so a plain request keeps serving the video.
    """
    key = _cache_key(url)
    row = db_query(
        "SELECT file_id, file_ids FROM tunnel_cache WHERE url = ?",
        (key,),
        fetchone=True,
    )
    if row:
        primary = bool(row[0] or row[1])
        db_query(
            "UPDATE tunnel_cache SET audio_file_id = ?, "
            + ("" if primary else "kind = 'audio', ")
            + "title = COALESCE(NULLIF(?, ''), title) WHERE url = ?",
            (file_id, title, key),
            commit=True,
        )
        return
    db_query(
        "INSERT INTO tunnel_cache (url, result_url, title, thumb, created_at, audio_file_id, kind) VALUES (?, '', ?, '', ?, ?, 'audio')",
        (key, title, time.time(), file_id),
        commit=True,
    )

