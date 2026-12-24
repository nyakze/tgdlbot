"""Media machinery: format selection, downloading, compatibility remuxing."""

import functools
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, urlparse

import requests
import yt_dlp
try:
    from curl_cffi import requests as cffi_requests
except ImportError:  # curl_cffi is installed with yt-dlp[curl-cffi]
    cffi_requests = None
from yt_dlp.utils import DownloadCancelled, DownloadError, encode_base_n

try:
    from yt_dlp.networking.impersonate import ImpersonateTarget
except ImportError:  # curl_cffi not available
    ImpersonateTarget = None

import config
from formatting import _fmt_bytes
from settings import (
    data_dir,
    fallback_proxy_url,
    guest_maxsize,
    impersonate_target,
    js_runtime,
    max_filesize,
    max_height_default,
    pot_provider_url,
    relay_proxy_urls,
    transcode_maxsize,
    yandex_oauth_token,
)
from status import YdlStageLogger
from storage import (
    access_log,
    canonical_url,
    db_query,
    decrypt_cookie,
    get_global_cookie_file,
    platform_for_url,
    _domain_matches,
)

# extensions delivered as audio messages (/audio output and audio-only sources
# like SoundCloud, Bandcamp or podcasts)
AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wav")


AUTH_ERROR_MARKERS = (
    "sign in",
    "login required",
    "log in to access",
    "cookies are no longer valid",
    "not a bot",
    "http error 401",
    "http error 403",
    "confirm your age",
    "members-only",
    "private account",
    "requiring login",
    # Instagram's logged-out ruling for posts hidden from some audiences
    # (age/sensitive gate): the same post extracts from a logged-in session.
    # Matching the tail keeps the typographic apostrophe variant covered.
    "available to everyone",
    "certain audiences",
    # yt-dlp's generic login hint appended by raise_login_required
    "use --cookies",
    # VK audio web session rejected/missing (admin uploads cookies via /cookies)
    "vk-audio-needs-cookies",
)


def _is_auth_error(e: Exception) -> bool:
    err = str(e).lower()
    if isinstance(e, subprocess.CalledProcessError) and e.stderr:
        err += " " + e.stderr.lower()
    return any(marker in err for marker in AUTH_ERROR_MARKERS)


def _is_ig_cookie_probe_error(e: Exception) -> bool:
    """Instagram's logged-in media-info call rejected the stored cookies.

    The stored session is an Instagram *app* session — the web
    `/media/<id>/info/` endpoint answers HTTP 400 for some posts even though
    anonymous extraction of the same public post works. For gated posts it
    serves a login/challenge HTML page instead of JSON, which surfaces as
    `Failed to parse JSON ... '<!DOCTYPE ...'`. Callers retry without the
    cookie file.
    """
    err = str(e).lower()
    if "video info extraction failed" in err and "http error 4" in err:
        return True
    return "failed to parse json" in err and (
        "<!doctype" in err or "<html" in err
    )


def _route_name(proxy: str | None) -> str:
    """Human-readable gateway label for stats: direct / relayN / home."""
    if not proxy:
        return "direct"
    if fallback_proxy_url and proxy == fallback_proxy_url:
        return "home"
    for i, r in enumerate(relay_proxy_urls):
        if r == proxy:
            return f"relay{i + 1}"
    return "direct"


def _user_max_height(user_id: int | None) -> int:
    """Per-user resolution cap (hidden /quality command), fallback to config."""
    if user_id:
        try:
            row = db_query(
                "SELECT value FROM bot_kv WHERE key = ?", (f"quality:{user_id}",),
                fetchone=True,
            )
            if row and row[0]:
                return int(row[0])
        except Exception:
            pass
    return max_height_default


def _format_size(f: dict) -> float | None:
    return f.get("filesize") or f.get("filesize_approx")


def _select_format(
    ctx: dict, max_height: int | None = None, max_size: int | None = None
):
    """yt-dlp format selector: best video (+ m4a audio) that fits the size cap.

    Avoids VP9/AV1/HEVC since they don't play everywhere on Telegram (formats with
    unknown codecs, like Instagram's progressive ones, are usually H.264). Formats
    with unknown size are only used when nothing with a known size fits; yt-dlp's
    max_filesize still guards those during the download.

    `max_height` caps the resolution (default from config, usually 720p) —
    keeps downloads small; only if nothing fits the cap is the smallest
    available format used. `max_size` is the effective download cap for this
    path (guest jobs pass min(max_filesize, guest_maxsize)) — the manifest
    sizes must fit it, or yt-dlp aborts the stream halfway through.
    """
    non_h264_codecs = ("vp", "av01", "hev", "hvc", "h265", "bytevc")
    formats = ctx["formats"]  # sorted worst -> best by yt-dlp
    audios = [
        f
        for f in formats
        if f.get("vcodec") == "none"
        and f.get("acodec") != "none"
        and f.get("ext") in ("m4a", "mp4")
    ]
    best_audio = audios[-1] if audios else None

    candidates: list[tuple[float | None, dict]] = []
    for f in formats:
        if f.get("vcodec") == "none":
            continue
        if f.get("acodec") != "none":
            candidates.append((_format_size(f), f))
        elif best_audio and f.get("ext") == "mp4":
            video_size, audio_size = _format_size(f), _format_size(best_audio)
            candidates.append(
                (
                    video_size + audio_size if video_size and audio_size else None,
                    {
                        "format_id": f"{f['format_id']}+{best_audio['format_id']}",
                        "ext": "mp4",
                        "requested_formats": [f, best_audio],
                        "protocol": f"{f.get('protocol')}+{best_audio.get('protocol')}",
                        "width": f.get("width"),
                        "height": f.get("height"),
                        "vcodec": f.get("vcodec"),
                        "acodec": best_audio.get("acodec"),
                    },
                )
            )

    h264_only = [
        c
        for c in candidates
        if not (c[1].get("vcodec") or "").lower().startswith(non_h264_codecs)
    ]
    # iOS can't decode VP9/AV1/HEVC in MP4 (broken playback, broken aspect
    # ratio, can't save) — never pick them while any H.264-ish format exists,
    # even if its size is unknown while theirs is known.
    candidates = h264_only or candidates

    # Resolution cap: prefer formats within `max_height`; if none fit (some
    # sources only publish 1080p+), fall back to the smallest available.
    cap = max_height if max_height is not None else max_height_default
    if cap:
        heights = [c[1].get("height") or 0 for c in candidates]
        if any(h and h <= cap for h in heights):
            candidates = [
                c for c in candidates if not c[1].get("height") or c[1]["height"] <= cap
            ]
        elif any(heights):
            smallest = min(h for h in heights if h)
            candidates = [c for c in candidates if (c[1].get("height") or 0) <= smallest]

    if not candidates:
        if formats:
            yield formats[-1]
        return

    def rank(item: tuple[int, tuple[float | None, dict]]) -> tuple[bool, int]:
        index, (_, f) = item
        vcodec = (f.get("vcodec") or "").lower()
        return (not vcodec.startswith(non_h264_codecs), index)

    indexed = list(enumerate(candidates))
    budget = (max_size if max_size is not None else max_filesize) * 0.95
    fitting = [c for c in indexed if c[1][0] and c[1][0] <= budget]
    unknown = [c for c in indexed if not c[1][0]]

    if fitting:
        yield max(fitting, key=rank)[1][1]
    elif unknown:
        yield max(unknown, key=rank)[1][1]
    else:
        # Everything is too big: pick the smallest so yt-dlp aborts with a clear reason
        yield min(candidates, key=lambda c: c[0] or 0)[1]


def _is_transient_error(e: Exception) -> bool:
    """Check if a yt-dlp error is transient (rate limiting, network issue) and worth retrying."""
    if isinstance(e, DownloadCancelled):
        return False

    err = str(e).lower()

    if any(
        phrase in err
        for phrase in ["rate-limit", "rate limit", "too many requests", "429"]
    ):
        return True

    if "confirm your age" in err or "inappropriate for some users" in err:
        return False

    if "[youtube]" in err and "sign in" in err:
        return True

    if "login required" in err:
        return True

    if "http error 5" in err:
        return True

    if any(
        phrase in err
        for phrase in [
            "timeout",
            "connection reset",
            "connection refused",
            "connection closed",
            "eof",
            "name resolution",
        ]
    ):
        return True

    return False


def _cookie_for(url: str, tag: str) -> str | None:
    """Write platform cookies to a temp file, return its path (or None)."""
    platform = platform_for_url(url)
    if not platform:
        return None
    # Unique name: guest/inline jobs run concurrently and share the output
    # folder — a fixed path lets one job delete the cookie file under another
    # gallery-dl/yt-dlp process.
    path = (
        f"{config.output_folder}/cookies_{tag}_{platform}_"
        f"{secrets.token_hex(4)}.txt"
    )
    return path if get_global_cookie_file(platform, path) else None


def _proxy_chain() -> list[str | None]:
    """Retry chain for downloads: direct → random relay VPS → home fallback."""
    relays = list(relay_proxy_urls)
    random.shuffle(relays)
    chain: list[str | None] = [None, *relays]
    if fallback_proxy_url:
        chain.append(fallback_proxy_url)
    return chain


def _probe_video_meta(path: str) -> dict:
    """Probe the delivered file: codec + display width/height + duration.

    Telegram's own media detection silently gives up on bigger files (observed
    on ~20 MB ones): sendVideo then stamps default 320x320 / duration 0
    attributes and iOS renders a square, unsavable video. So the values are
    probed here and sent explicitly with the message. Portrait phone clips are
    stored landscape + rotation matrix — Telegram wants display dimensions,
    hence the swap. Never raises: missing values just stay None.
    """
    meta = {"codec": "", "width": None, "height": None, "duration": None}
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries",
                "stream=codec_name,width,height:stream_side_data=rotation"
                ":format=duration",
                "-of", "json", path,
            ],
            capture_output=True, text=True, timeout=60,
        )
        data = json.loads(out.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        width, height = stream.get("width"), stream.get("height")
        rotation = next(
            (
                sd.get("rotation")
                for sd in (stream.get("side_data_list") or [])
                if sd.get("rotation")
            ),
            0,
        )
        if width and height and abs(rotation) % 180 == 90:
            width, height = height, width
        meta["codec"] = stream.get("codec_name") or ""
        meta["width"] = width or None
        meta["height"] = height or None
        duration = float((data.get("format") or {}).get("duration") or 0)
        meta["duration"] = int(round(duration)) or None
    except Exception:
        pass
    return meta


def _probe_audio_meta(path: str) -> dict:
    """duration + title/artist tags of an audio file (ffprobe).

    Without them send_audio writes duration 0 (the player shows 00:00 until
    playback starts) and the bare file name as the track title.
    """
    meta = {"duration": None, "title": "", "artist": ""}
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration:format_tags=title,artist",
                "-of", "json", path,
            ],
            capture_output=True, text=True, timeout=60,
        )
        data = json.loads(out.stdout or "{}")
        fmt = data.get("format") or {}
        tags = {str(k).lower(): v for k, v in (fmt.get("tags") or {}).items()}
        meta["title"] = str(tags.get("title") or "").strip()
        meta["artist"] = str(tags.get("artist") or "").strip()
        duration = float(fmt.get("duration") or 0)
        meta["duration"] = int(round(duration)) or None
    except Exception:
        pass
    return meta


def _video_send_params(path: str, fallback: dict | None = None) -> dict:
    """width/height/duration kwargs for send_video / InputMediaVideo.

    Probed from the actual file; `fallback` (the yt-dlp download entry) fills
    in what the probe could not read. Unknown values are omitted entirely —
    the API treats them as "detect yourself", which is exactly what fails.
    """
    meta = _probe_video_meta(path)
    fb = fallback or {}
    params = {}
    width = meta["width"] or fb.get("width")
    height = meta["height"] or fb.get("height")
    duration = meta["duration"] or fb.get("duration")
    if width:
        params["width"] = int(width)
    if height:
        params["height"] = int(height)
    if duration:
        params["duration"] = int(round(float(duration)))
    return params


def _remux_faststart(path: str, on_stage=None) -> tuple[str, bool]:
    """Make the file stream progressively and play everywhere (incl. iOS).

    Normally just moves the moov atom to the front (faststart). If the video
    is not H.264 (e.g. VP9/AV1 — which iOS can't decode: broken aspect
    ratio, no playback, can't save), it is transcoded to H.264/AAC first.
    Returns (path, transcoded) — the flag feeds the /stats counter.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".mp4", ".m4v", ".mov"):
        return path, False
    codec = _probe_video_meta(path)["codec"]
    transcoded = False
    tmp = path + ".fs.mp4"
    try:
        if codec in ("", "h264"):
            cmd = [
                "ffmpeg", "-y", "-i", path,
                "-c", "copy", "-movflags", "+faststart", tmp,
            ]
        elif os.path.getsize(path) > transcode_maxsize:
            # Too big to transcode on this box (RAM/CPU) — deliver as-is,
            # just make it streamable. Some devices may not play the codec.
            access_log(
                f"transcode skipped ({codec}, {_fmt_bytes(os.path.getsize(path))} > "
                f"{_fmt_bytes(transcode_maxsize)}): {os.path.basename(path)}"
            )
            cmd = [
                "ffmpeg", "-y", "-i", path,
                "-c", "copy", "-movflags", "+faststart", tmp,
            ]
        else:
            transcoded = True
            access_log(
                f"transcoding {codec} -> h264 for compatibility: "
                f"{os.path.basename(path)}"
            )
            if on_stage:
                try:
                    on_stage()
                except Exception:
                    pass
            cmd = [
                "ffmpeg", "-y", "-i", path,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k",
                "-movflags", "+faststart", tmp,
            ]
        subprocess.run(cmd, check=True, capture_output=True)
        os.replace(tmp, path)
    except Exception as e:
        access_log(f"faststart remux failed: {str(e)[:100]}")
        if os.path.exists(tmp):
            os.remove(tmp)
    return path, transcoded


def _sanitize_vk_subtitles(data) -> None:
    """Replace `title: null` in VK subtitle entries with `.srt`.

    yt-dlp's VK extractor (as of 2026.12.12/master) does
    `sub.get('title', '.srt').split('.')`; for videos whose subtitle list
    contains `"title": null` the default is not used, the call raises
    AttributeError and the whole extraction crashes (the bot then shows
    "unexpected error"). Walk parsed JSON payloads in place and fill in the
    default so the extractor keeps working.
    """
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            subs = node.get("subs")
            if isinstance(subs, list):
                for sub in subs:
                    if isinstance(sub, dict) and sub.get("title") is None:
                        sub["title"] = ".srt"
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)


def _patch_yt_dlp_vk_subs() -> None:
    """Apply the VK subtitle-title workaround without touching site-packages.

    VK extractors parse their API/page payloads through `_parse_json`
    (`_download_json` resolves the parser by name), so an override on
    VKBaseIE catches both the full-page and embed extraction paths.
    """
    try:
        from yt_dlp.extractor import vk as _vk
    except Exception:
        return
    base = _vk.VKBaseIE
    original = base._parse_json
    if getattr(original, "_tgdl_vk_subs_fix", False):
        return

    def _parse_json(self, json_string, *args, **kwargs):
        parsed = original(self, json_string, *args, **kwargs)
        _sanitize_vk_subtitles(parsed)
        return parsed

    _parse_json._tgdl_vk_subs_fix = True
    base._parse_json = _parse_json


_patch_yt_dlp_vk_subs()


def _ydl_net_opts() -> dict:
    """Shared yt-dlp options: TLS impersonation + PO token provider.

    Impersonation (curl-cffi) makes requests look like a real browser —
    without it YouTube answers "Sign in to confirm you're not a bot" from
    many IPs even with valid cookies.
    """
    opts: dict = {}
    if impersonate_target and ImpersonateTarget is not None:
        opts["impersonate"] = ImpersonateTarget.from_str(impersonate_target)
    if pot_provider_url:
        opts["extractor_args"] = {
            "youtubepot-bgutilhttp": {"base_url": [pot_provider_url]}
        }
    return opts


def _build_ydl_opts(
    token: str | int,
    format_sel,
    max_size: int,
    *,
    audio: bool = False,
    on_stage=None,
) -> dict:
    """Shared yt-dlp option skeleton for the PM and guest/inline paths.

    Keeps both delivery paths from drifting apart (they used to build their
    own dicts with subtle differences). Progress hooks and cookies differ per
    path and are added by the caller. `on_stage` receives stage keys
    ("fetching", "player", "token", "challenges", ...) as yt-dlp works
    through the extraction.
    """
    opts: dict = {
        "format": format_sel,
        # playlist_index keeps carousel entries from overwriting one file
        # (a single video renders it empty → "token_.ext")
        "outtmpl": f"{config.output_folder}/{token}_%(playlist_index|)s.%(ext)s",
        "max_filesize": max_size,
        "socket_timeout": 30,
        # yt-dlp caches player sigfuncs and friends; the container has no
        # writable HOME for the non-root bot user (/.cache -> PermissionError)
        "cachedir": os.path.join(data_dir, "yt-dlp-cache"),
    }
    if on_stage is not None:
        opts["logger"] = YdlStageLogger(on_stage)
    if audio:
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3"},
            # title/artist tags: players and cache-hit audio show a real name
            {"key": "FFmpegMetadata"},
        ]
    if js_runtime is not None:
        opts["js_runtimes"] = js_runtime
        opts["remote_components"] = {"ejs:github"}
    opts.update(_ydl_net_opts())
    return opts


def _moon_bar(perc: float) -> tuple[str, str]:
    """Cute progress indicators: moon phase (🌑→🌕) + a block bar."""
    index = min(4, int(perc) // 20)
    return ["🌑", "🌒", "🌓", "🌔", "🌕"][index], "▰" * index + "▱" * (5 - index)


# --- Yandex Music ----------------------------------------------------------
# music.yandex.ru's web handlers (what yt-dlp uses) are dead: the site now
# answers them with its SPA page instead of JSON. The official API works, but
# needs an OAuth token — link an account with the /yamusic command. Download
# flow mirrors yandex-music-api / yamusic-tui: download-info -> signed link.

_YAMUSIC_TRACK_RE = re.compile(
    r"/album/(?P<album>\d+)/track/(?P<track>\d+)"
)
_YAMUSIC_ALBUM_RE = re.compile(r"/album/(?P<album>\d+)(?:/|$|[?#])")
_YAMUSIC_PLAYLIST_RE = re.compile(
    r"/(?:users/(?P<user>[^/?#]+)/)?playlists/(?P<playlist>[0-9A-Za-z_-]+)"
)
_YAMUSIC_HOST_RE = re.compile(r"https?://music\.yandex\.(?:ru|kz|ua|by|com)/")


def yamusic_track_id(url: str) -> tuple[str, str] | None:
    """(album_id, track_id) for a Yandex Music track URL, else None."""
    if not _YAMUSIC_HOST_RE.match(url or ""):
        return None
    m = _YAMUSIC_TRACK_RE.search(url or "")
    return (m.group("album"), m.group("track")) if m else None


def yamusic_album_id(url: str) -> str | None:
    """Album id for a Yandex Music album URL (no /track/ part), else None."""
    if not _YAMUSIC_HOST_RE.match(url or "") or yamusic_track_id(url):
        return None
    m = _YAMUSIC_ALBUM_RE.search(url or "")
    return m.group("album") if m else None


def yamusic_playlist_id(url: str) -> dict | None:
    """Reference for a Yandex Music playlist URL, else None.

    New share links use `/playlists/<uuid>`; legacy links look like
    `/users/<user>/playlists/<kind>`. Returns {"uuid": ...} or
    {"user": ..., "kind": ...}.
    """
    if not _YAMUSIC_HOST_RE.match(url or ""):
        return None
    m = _YAMUSIC_PLAYLIST_RE.search(url or "")
    if not m:
        return None
    user = m.group("user")
    if user:
        return {"user": user, "kind": m.group("playlist")}
    return {"uuid": m.group("playlist")}


def yamusic_non_track(url: str) -> bool:
    """True for Yandex Music URLs that are not a track, album or playlist.

    That is artist pages and the like — tracks, albums
    (`_fetch_yamusic_album`) and playlists (`_fetch_yamusic_playlist`) have
    their own API flows.
    """
    return bool(_YAMUSIC_HOST_RE.match(url or "")) and not (
        yamusic_track_id(url)
        or yamusic_album_id(url)
        or yamusic_playlist_id(url)
    )


_AUDIO_HOSTS = ("soundcloud.com", "bandcamp.com", "mixcloud.com", "audiomack.com", "hearthis.at")


def looks_like_audio(url: str) -> bool:
    """Best effort: this source delivers a track, not a video.

    Used for card texts ("the track will appear here") — wrong guesses only
    change wording, never behaviour.
    """
    if (
        yamusic_track_id(url)
        or yamusic_album_id(url)
        or yamusic_playlist_id(url)
        or vk_audio_playlist_id(url)
    ):
        return True
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return False
    return any(_domain_matches(host, h) for h in _AUDIO_HOSTS)


def yamusic_token() -> str:
    """OAuth token for the Yandex Music API (config value or /yamusic link)."""
    if yandex_oauth_token:
        return yandex_oauth_token
    row = db_query(
        "SELECT value FROM bot_kv WHERE key = 'yandex_oauth'", fetchone=True
    )
    if row and row[0]:
        return decrypt_cookie(row[0])
    raise DownloadError(
        "Yandex Music needs an OAuth token — run /yamusic to link an account"
    )


def _tag_mp3(path: str, meta: dict, cover_url: str | None = None) -> None:
    """Write ID3 tags (and cover art) into the mp3 — best effort, never raises.

    So Telegram/audio players show "Song — Artist" instead of the filename.
    """
    tmp = path + ".tag.mp3"
    cover = path + ".cover.jpg"
    have_cover = False
    try:
        if cover_url:
            r = requests.get(cover_url, timeout=30)
            if r.status_code == 200 and r.content:
                with open(cover, "wb") as f:
                    f.write(r.content)
                have_cover = True
        cmd = ["ffmpeg", "-y", "-i", path]
        if have_cover:
            cmd += ["-i", cover, "-map", "0:a", "-map", "1:0"]
        else:
            cmd += ["-map", "0:a"]
        cmd += ["-c", "copy", "-id3v2_version", "3"]
        for k, v in meta.items():
            if v:
                cmd += ["-metadata", f"{k}={v}"]
        if have_cover:
            cmd += [
                "-metadata:s:v", "title=Album cover",
                "-metadata:s:v", "comment=Front (Cover)",
            ]
        cmd += [tmp]
        subprocess.run(cmd, check=True, capture_output=True)
        os.replace(tmp, path)
    except Exception as e:
        access_log(f"id3 tagging failed: {str(e)[:100]}")
        if os.path.exists(tmp):
            os.remove(tmp)
    finally:
        if os.path.exists(cover):
            os.remove(cover)


def _yamusic_api_result(js: dict):
    """`result` from a Yandex Music API response, or a readable DownloadError."""
    if "result" not in js:
        err = js.get("error") or {}
        raise DownloadError(
            f"Yandex Music API error: {err.get('message') or err.get('name') or js}"
        )
    return js["result"]


def _yamusic_headers() -> dict:
    return {
        "Authorization": f"OAuth {yamusic_token()}",
        "X-Yandex-Music-Client": "YandexMusicAndroid/240",
    }


def _yamusic_download(track_id: str, headers: dict) -> bytes:
    """One track's audio bytes: download-info -> signed get-mp3 link."""
    try:
        # note the plural "/tracks/" — the singular form 404s
        infos = _yamusic_api_result(
            requests.get(
                f"https://api.music.yandex.net/tracks/{track_id}/download-info",
                headers=headers,
                timeout=30,
            ).json()
        )
    except DownloadError:
        raise
    except Exception as e:
        raise DownloadError(f"Yandex Music API error: {str(e)[:150]}")
    if not infos:
        raise DownloadError("Yandex Music: no downloadable formats for this track")
    # mp3 plays everywhere (iOS!) — prefer it, best bitrate first
    infos.sort(key=lambda d: (d.get("codec") != "mp3", -(d.get("bitrate") or 0)))
    try:
        xml = requests.get(infos[0]["downloadInfoUrl"], timeout=30).text
        root = ET.fromstring(xml)
        host = root.findtext("host") or ""
        path = root.findtext("path") or ""
        ts = root.findtext("ts") or ""
        s = root.findtext("s") or ""
        key = hashlib.md5(
            ("XGRlBW9FXlekgbPrRHuSiA" + path[1:] + s).encode()
        ).hexdigest()
        resp = requests.get(
            f"https://{host}/get-mp3/{key}/{ts}{path}?track-id={track_id}",
            timeout=300,
        )
        resp.raise_for_status()
    except Exception as e:
        raise DownloadError(f"Yandex Music download failed: {str(e)[:150]}")
    return resp.content


def _yamusic_meta(
    track: dict, album: dict | None = None, position: int | None = None
) -> tuple[dict, str, str, str]:
    """(ID3 tags, title, artists, cover URL) for one API track object."""
    artists = ", ".join(
        a.get("name", "") for a in track.get("artists", []) if a.get("name")
    )
    title = track.get("title") or str(track.get("id") or "")
    album_info = album or (track.get("albums") or [{}])[0]
    cover = album_info.get("coverUri") or track.get("coverUri") or ""
    if cover:
        cover = "https://" + cover.replace("%%", "orig")
    if position is not None:
        track_no = (track.get("trackPosition") or {}).get("index") or position
    else:
        track_no = (album_info.get("trackPosition") or {}).get("index") or ""
    meta = {
        "title": title,
        "artist": artists,
        "album": album_info.get("title") or "",
        "date": album_info.get("year") or "",
        "track": track_no or "",
        "genre": track.get("genre") or "",
    }
    return meta, title, artists, cover


def _write_yamusic_track(
    track_id: str,
    track: dict,
    out_dir: str,
    headers: dict,
    *,
    album: dict | None = None,
    position: int | None = None,
    page_url: str = "",
) -> tuple[str, dict]:
    """Download + tag one API track object. (path, info)."""
    content = _yamusic_download(track_id, headers)
    meta, title, artists, cover = _yamusic_meta(track, album, position)
    full_title = f"{artists} - {title}" if artists else title
    out = os.path.join(out_dir, f"yamusic_{track_id}.mp3")
    with open(out, "wb") as f:
        f.write(content)
    # proper ID3 tags so players show "Song — Artist", not the filename
    _tag_mp3(out, meta, cover_url=cover or None)
    access_log(f"yandex music downloaded: {full_title[:80]}")
    info = {
        "id": track_id,
        "title": full_title[:200],
        "artist": artists,
        "webpage_url": page_url,
        "thumbnail": cover or None,
        "duration": (track.get("durationMs") or 0) / 1000 or None,
    }
    return out, info


def _fetch_yamusic_track(url: str, out_dir: str) -> tuple[str, dict]:
    """Download one Yandex Music track via the official API. (path, info)."""
    _, track_id = yamusic_track_id(url)
    headers = _yamusic_headers()
    try:
        # metadata: POST /tracks (batch form), like yandex-music-api does
        track = _yamusic_api_result(
            requests.post(
                "https://api.music.yandex.net/tracks",
                data={"track-ids": track_id, "with-positions": "False"},
                headers=headers,
                timeout=30,
            ).json()
        )[0]
    except DownloadError:
        raise
    except Exception as e:
        raise DownloadError(f"Yandex Music API error: {str(e)[:150]}")
    return _write_yamusic_track(
        str(track_id), track, out_dir, headers, page_url=url
    )


def _fetch_yamusic_album(
    url: str, out_dir: str, on_track=None, max_tracks: int = 50
) -> tuple[list[str], list[dict], dict]:
    """Download every track of a Yandex Music album via the official API.

    Returns (paths, per-track infos, album info). `on_track(done, total, title)`
    is called before each track download so the status card can show progress.
    A single broken track is skipped; the album still delivers the rest.
    """
    album_id = yamusic_album_id(url)
    if not album_id:
        raise DownloadError("Not a Yandex Music album URL")
    headers = _yamusic_headers()
    try:
        # one request gives the whole track list with full metadata
        album = _yamusic_api_result(
            requests.get(
                f"https://api.music.yandex.net/albums/{album_id}/with-tracks",
                headers=headers,
                timeout=30,
            ).json()
        )
    except DownloadError:
        raise
    except Exception as e:
        raise DownloadError(f"Yandex Music API error: {str(e)[:150]}")

    tracks = [
        t for volume in (album.get("volumes") or []) for t in (volume or [])
    ]
    if not tracks and album.get("tracks"):  # alternate response shape
        tracks = list(album["tracks"])
    playable = [
        t for t in tracks
        if t.get("id") is not None and t.get("available") is not False
    ]
    if not playable:
        raise DownloadError("Yandex Music: this album has no downloadable tracks")

    selected = playable[:max_tracks]
    paths: list[str] = []
    infos: list[dict] = []
    errors: list[str] = []
    for idx, track in enumerate(selected, start=1):
        track_id = str(track["id"])
        label = track.get("title") or track_id
        if on_track:
            try:
                on_track(idx, len(selected), label)
            except Exception:
                pass
        try:
            path, info = _write_yamusic_track(
                track_id,
                track,
                out_dir,
                headers,
                album=album,
                position=idx,
                page_url=(
                    f"https://music.yandex.ru/album/{album_id}/track/{track_id}"
                ),
            )
            paths.append(path)
            infos.append(info)
        except DownloadError as e:
            errors.append(f"{label}: {str(e)[:120]}")
            access_log(
                f"yandex music track skipped ({track_id}): {str(e)[:120]}"
            )
    if not paths:
        detail = errors[-1] if errors else "no downloadable tracks"
        raise DownloadError(f"Yandex Music album failed: {detail}")

    cover = album.get("coverUri") or ""
    if cover:
        cover = "https://" + cover.replace("%%", "orig")
    info = {
        "id": album_id,
        "title": album.get("title") or f"Album {album_id}",
        "webpage_url": url,
        "thumbnail": cover or None,
        "track_count": len(playable),
        "downloaded": len(paths),
        "truncated": max(0, len(playable) - len(selected)),
        "limit": max_tracks,
        "errors": errors,
    }
    return paths, infos, info


def _yamusic_playlist_tracks(playlist: dict, headers: dict) -> list[dict]:
    """Normalize playlist entries into full track objects.

    Playlist responses may wrap tracks as `{id, track}` or ship short entries
    without metadata (when `rich-tracks` is not honored, or for legacy
    entries). Missing metadata is resolved in one batch via `POST /tracks`.
    """
    tracks: list[dict] = []
    missing: list[str] = []
    for entry in playlist.get("tracks") or []:
        if isinstance(entry, dict) and isinstance(entry.get("track"), dict):
            track = dict(entry["track"])
            if track.get("id") is None and entry.get("id") is not None:
                track["id"] = entry.get("id")
            if "available" not in track and "available" in entry:
                track["available"] = entry["available"]
        elif isinstance(entry, dict):
            track = dict(entry)
        elif entry is not None:
            track = {"id": entry}
        else:
            continue
        track_id = track.get("id") or track.get("realId")
        if track_id is None:
            continue
        if track.get("id") is None:
            track["id"] = track_id
        if not track.get("title"):
            missing.append(str(track_id))
        tracks.append(track)
    if missing:
        try:
            detailed = _yamusic_api_result(
                requests.post(
                    "https://api.music.yandex.net/tracks",
                    data={
                        "track-ids": ",".join(missing),
                        "with-positions": "False",
                    },
                    headers=headers,
                    timeout=30,
                ).json()
            ) or []
        except Exception as e:
            access_log(
                f"yandex music playlist metadata failed: {str(e)[:120]}"
            )
            detailed = []
        by_id = {
            str(t.get("id")): t
            for t in detailed
            if isinstance(t, dict) and t.get("id") is not None
        }
        if by_id:
            tracks = [
                by_id.get(str(t.get("id")), t) if not t.get("title") else t
                for t in tracks
            ]
    return tracks


def _fetch_yamusic_playlist(
    url: str, out_dir: str, on_track=None, max_tracks: int = 50
) -> tuple[list[str], list[dict], dict]:
    """Download every track of a Yandex Music playlist via the official API.

    Supports both `/playlists/<uuid>` share links and legacy
    `/users/<user>/playlists/<kind>` links. Returns (paths, per-track infos,
    playlist info); PM-only like albums. Broken tracks are skipped.
    """
    ref = yamusic_playlist_id(url)
    if not ref:
        raise DownloadError("Not a Yandex Music playlist URL")
    headers = _yamusic_headers()
    if ref.get("uuid"):
        endpoint = f"https://api.music.yandex.net/playlist/{ref['uuid']}"
    else:
        endpoint = (
            f"https://api.music.yandex.net/users/{ref['user']}"
            f"/playlists/{ref['kind']}"
        )
    try:
        playlist = _yamusic_api_result(
            requests.get(
                f"{endpoint}?page-size=100&rich-tracks=true",
                headers=headers,
                timeout=30,
            ).json()
        )
    except DownloadError:
        raise
    except Exception as e:
        raise DownloadError(f"Yandex Music API error: {str(e)[:150]}")

    tracks = _yamusic_playlist_tracks(playlist, headers)
    playable = [
        t for t in tracks
        if t.get("id") is not None and t.get("available") is not False
    ]
    if not playable:
        raise DownloadError("Yandex Music: this playlist has no downloadable tracks")

    selected = playable[:max_tracks]
    paths: list[str] = []
    infos: list[dict] = []
    errors: list[str] = []
    for idx, track in enumerate(selected, start=1):
        track_id = str(track["id"])
        label = track.get("title") or track_id
        if on_track:
            try:
                on_track(idx, len(selected), label)
            except Exception:
                pass
        albums = track.get("albums") or []
        album = albums[0] if albums and isinstance(albums[0], dict) else {}
        album_id = album.get("id")
        page_url = (
            f"https://music.yandex.ru/album/{album_id}/track/{track_id}"
            if album_id else url
        )
        try:
            path, info = _write_yamusic_track(
                track_id,
                track,
                out_dir,
                headers,
                position=idx,
                page_url=page_url,
            )
            paths.append(path)
            infos.append(info)
        except DownloadError as e:
            errors.append(f"{label}: {str(e)[:120]}")
            access_log(
                f"yandex music track skipped ({track_id}): {str(e)[:120]}"
            )
    if not paths:
        detail = errors[-1] if errors else "no downloadable tracks"
        raise DownloadError(f"Yandex Music playlist failed: {detail}")

    cover = ""
    cover_obj = playlist.get("cover")
    if isinstance(cover_obj, dict):
        cover = cover_obj.get("uri") or ""
    if not cover:
        cover = playlist.get("coverUri") or playlist.get("ogImage") or ""
    if cover and not cover.startswith(("http://", "https://")):
        cover = "https://" + cover.replace("%%", "orig")
    else:
        cover = cover.replace("%%", "orig")
    playlist_ref = ref.get("uuid") or f"{ref.get('user')}:{ref.get('kind')}"
    info = {
        "id": playlist_ref,
        "title": playlist.get("title") or f"Playlist {playlist_ref}",
        "webpage_url": url,
        "thumbnail": cover or None,
        "track_count": len(playable),
        "downloaded": len(paths),
        "truncated": max(0, len(playable) - len(selected)),
        "limit": max_tracks,
        "errors": errors,
    }
    return paths, infos, info


# --- VK Music ---------------------------------------------------------------
# VK audio is not exposed by yt-dlp and the site requires a logged-in web
# session. The protocol follows the current VK web player: exchange the
# browser cookies (admin-uploaded via /cookies) for a short-lived web token at
# login.vk.ru, then call the private web.api.vk.ru music methods. Track URLs
# are short-lived HLS links, so each track is resolved right before ffmpeg
# downloads it.

_VK_HOST_RE = re.compile(r"https?://(?:[a-z0-9-]+\.)*(?:vk\.ru|vk\.com)/", re.I)
_VK_AUDIO_PLAYLIST_RE = re.compile(
    r"/(?:audio_playlist|music/(?:playlist|album)/)"
    r"(?P<owner>-?\d+)_(?P<playlist>\d+)"
    r"(?:_(?P<key>[A-Za-z0-9_-]+))?"
)
_VK_WEB_TOKEN_URL = "https://login.vk.ru/?act=web_token"
_VK_API_BASE = "https://web.api.vk.ru/method/"
_VK_WEB_APP_ID = "6287487"
_VK_API_VERSION = "5.289"
_VK_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36"
)
_VK_COOKIE_DOMAINS = ("vk.com", "vk.ru")
_VK_READ_METHODS = {
    "audio.get",
    "audio.getById",
    "audio.getPlaylists",
}


def vk_audio_playlist_id(url: str) -> dict | None:
    """Parsed VK audio playlist reference for a VK Music playlist URL.

    Supports `vk.ru/audio_playlist<owner>_<id>`, `vk.com/music/playlist/...`
    and `music/album/...` links (including m.vk.com and optional access keys).
    Returns {"owner_id", "playlist_id", "access_key"} or None.
    """
    if not _VK_HOST_RE.match(url or ""):
        return None
    m = _VK_AUDIO_PLAYLIST_RE.search(url or "")
    if not m:
        return None
    key = m.group("key") or ""
    if not key:
        try:
            query = parse_qs(urlparse(url).query)
            key = (query.get("access_key") or [""])[0]
        except ValueError:
            key = ""
    return {
        "owner_id": int(m.group("owner")),
        "playlist_id": int(m.group("playlist")),
        "access_key": key or None,
    }


def _vk_cookie_header(path: str) -> str:
    """Cookie header with VK cookies (vk.ru wins over duplicate vk.com names)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            data = f.read()
    except OSError:
        return ""
    chosen: dict[str, tuple[str, str]] = {}
    for line in data.splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain = parts[0].lstrip(".").lower()
        if not any(_domain_matches(domain, d) for d in _VK_COOKIE_DOMAINS):
            continue
        name, value = parts[5], parts[6]
        previous = chosen.get(name)
        if previous and _domain_matches(previous[0], "vk.ru") and not _domain_matches(domain, "vk.ru"):
            continue
        chosen[name] = (domain, value)
    return "; ".join(f"{name}={value}" for name, (_, value) in chosen.items())


class _VkAudioClient:
    """Minimal client for the private VK web music API."""

    def __init__(self, cookie: str):
        self.cookie = cookie
        self.token = ""
        self.expires = 0
        self.last_request = 0.0

    def _headers(self) -> dict:
        return {
            "User-Agent": _VK_USER_AGENT,
            "Origin": "https://vk.ru",
            "Referer": "https://vk.ru/",
            "Cookie": self.cookie,
        }

    def _refresh_token(self) -> str:
        try:
            r = requests.post(
                _VK_WEB_TOKEN_URL,
                data={"version": "1", "app_id": _VK_WEB_APP_ID},
                headers=self._headers(),
                timeout=30,
                allow_redirects=False,
            )
        except Exception as e:
            raise DownloadError(f"VK Music request failed: {str(e)[:150]}")
        if r.status_code in (301, 302, 303, 307, 308, 401):
            raise DownloadError("vk-audio-needs-cookies")
        if r.status_code >= 400:
            raise DownloadError(f"VK Music auth failed: HTTP {r.status_code}")
        try:
            data = (r.json() or {}).get("data") or {}
        except Exception:
            raise DownloadError("vk-audio-needs-cookies")
        token = data.get("access_token") or ""
        if not token:
            raise DownloadError("vk-audio-needs-cookies")
        self.token = token
        try:
            self.expires = int(data.get("expires") or 0)
        except (TypeError, ValueError):
            self.expires = 0
        return token

    def _ensure_token(self, force: bool = False) -> str:
        if force or not self.token or (
            self.expires and self.expires <= time.time() + 120
        ):
            return self._refresh_token()
        return self.token

    def _throttle(self) -> None:
        # Keep the same gentle pacing as the official web player.
        wait = self.last_request + 0.4 - time.time()
        if wait > 0:
            time.sleep(wait)
        self.last_request = time.time()

    def call(self, method: str, params: dict | None = None):
        read = method in _VK_READ_METHODS
        refreshed = False
        retries = 0
        while True:
            token = self._ensure_token(force=False)
            self._throttle()
            form = dict(params or {})
            form.update(
                {
                    "access_token": token,
                    "v": _VK_API_VERSION,
                    "client_id": _VK_WEB_APP_ID,
                    "lang": "ru",
                }
            )
            try:
                r = requests.post(
                    f"{_VK_API_BASE}{method}",
                    data=form,
                    headers=self._headers(),
                    timeout=30,
                    allow_redirects=False,
                )
            except Exception as e:
                raise DownloadError(f"VK Music request failed: {str(e)[:150]}")
            if r.status_code in (301, 302, 303, 307, 308, 401):
                raise DownloadError("vk-audio-needs-cookies")
            if r.status_code == 429:
                if read and retries < 2:
                    retries += 1
                    time.sleep(2 * retries)
                    continue
                raise DownloadError("VK Music API rate limited")
            if r.status_code >= 400:
                raise DownloadError(f"VK Music API HTTP {r.status_code}")
            try:
                value = r.json() or {}
            except Exception:
                raise DownloadError("VK Music API returned invalid JSON")
            error = value.get("error")
            if error:
                try:
                    code = int(error.get("error_code") or -1)
                except (TypeError, ValueError):
                    code = -1
                if code == 5 and read and not refreshed:
                    self._refresh_token()
                    refreshed = True
                    continue
                if code == 6 and read and retries < 2:
                    retries += 1
                    time.sleep(2 * retries)
                    continue
                if code == 5:
                    raise DownloadError("vk-audio-needs-cookies")
                if code in (14, 17, 24):
                    raise DownloadError("VK Music API requires verification")
                msg = error.get("error_msg") or f"code {code}"
                raise DownloadError(f"VK Music API error: {str(msg)[:150]}")
            if "response" not in value:
                raise DownloadError("VK Music API: empty response")
            return value["response"]


def _vk_page_items(response) -> tuple[list[dict], int]:
    """(items, total count) from a VK `{count, items}` or list response."""
    if isinstance(response, list):
        return response, len(response)
    if isinstance(response, dict):
        items = response.get("items") or []
        try:
            count = int(response.get("count") or len(items))
        except (TypeError, ValueError):
            count = len(items)
        return list(items), count
    return [], 0


def _vk_track_key(track: dict) -> str:
    return f"{track.get('owner_id')}_{track.get('id')}"


def _vk_track_restricted(track: dict) -> bool:
    if track.get("id") is None:
        return True
    restricted = track.get("content_restricted")
    if restricted is None:
        return False
    try:
        return bool(int(restricted))
    except (TypeError, ValueError):
        return bool(restricted)


def _vk_track_api_id(track: dict) -> str:
    key = _vk_track_key(track)
    access_key = track.get("access_key")
    return f"{key}_{access_key}" if access_key else key


def _vk_cover_url(obj: dict) -> str:
    """Best available cover URL from a VK track/playlist object."""
    if not isinstance(obj, dict):
        return ""
    album = obj.get("album") if isinstance(obj.get("album"), dict) else {}
    for holder in (album.get("thumb"), obj.get("thumb"), obj.get("photo")):
        if not isinstance(holder, dict):
            continue
        for field in ("photo_1200", "photo_600", "photo_300", "photo_130"):
            if holder.get(field):
                return str(holder[field])
    return ""


def _vk_playlist_meta(client: _VkAudioClient, owner_id: int, playlist_id: int) -> dict:
    """Playlist title/cover from audio.getPlaylists (best effort)."""
    try:
        page = client.call(
            "audio.getPlaylists",
            {"owner_id": str(owner_id), "offset": "0", "count": "100"},
        )
        items, _ = _vk_page_items(page)
        for item in items:
            try:
                item_id = int(item.get("id") or 0)
            except (TypeError, ValueError):
                continue
            if item_id == playlist_id:
                return item
    except DownloadError:
        pass
    return {}


def _vk_resolve_track(client: _VkAudioClient, track: dict) -> dict:
    """Refresh a track's signed media URL via audio.getById."""
    try:
        response = client.call("audio.getById", {"audios": _vk_track_api_id(track)})
        items = response if isinstance(response, list) else _vk_page_items(response)[0]
        for item in items:
            if _vk_track_key(item) == _vk_track_key(track) and item.get("url"):
                return item
        if len(items) == 1 and items[0].get("url"):
            return items[0]
    except DownloadError as e:
        access_log(f"vk audio resolve failed for {_vk_track_key(track)}: {str(e)[:120]}")
    if track.get("url"):
        return track
    raise DownloadError(f"VK track {_vk_track_key(track)} has no playable URL")


def _vk_download_track(url: str, out_path: str) -> None:
    """Download a VK HLS audio URL to an mp3 with ffmpeg."""
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-user_agent", _VK_USER_AGENT,
        "-referer", "https://vk.ru/",
        "-i", url,
        "-vn", "-c:a", "libmp3lame", "-q:a", "0",
        out_path,
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
    except subprocess.CalledProcessError as e:
        detail = (e.stderr or b"").decode("utf-8", "replace")[-180:].strip()
        raise DownloadError(f"VK audio download failed: {detail or 'ffmpeg error'}")
    except subprocess.TimeoutExpired:
        raise DownloadError("VK audio download timed out")
    except Exception as e:
        raise DownloadError(f"VK audio download failed: {str(e)[:150]}")


def _write_vk_audio_track(
    client: _VkAudioClient,
    track: dict,
    out_dir: str,
    *,
    playlist_url: str = "",
    playlist_title: str = "",
    position: int | None = None,
    file_prefix: str = "",
) -> tuple[str, dict]:
    resolved = _vk_resolve_track(client, track)
    track_key = _vk_track_key(resolved)
    out = os.path.join(out_dir, f"{file_prefix}vk_{track_key}.mp3")
    _vk_download_track(resolved["url"], out)
    artist = resolved.get("artist") or ", ".join(
        a.get("name", "")
        for a in (resolved.get("main_artists") or [])
        if isinstance(a, dict) and a.get("name")
    )
    title = resolved.get("title") or track_key
    album_info = resolved.get("album") if isinstance(resolved.get("album"), dict) else {}
    cover = _vk_cover_url(resolved) or _vk_cover_url(track)
    meta = {
        "title": title,
        "artist": artist,
        "album": album_info.get("title") or playlist_title or "",
    }
    if position is not None:
        meta["track"] = position
    _tag_mp3(out, meta, cover_url=cover or None)
    full_title = f"{artist} - {title}" if artist else title
    access_log(f"vk audio downloaded: {full_title[:80]}")
    info = {
        "id": track_key,
        "title": full_title[:200],
        "artist": artist,
        "webpage_url": playlist_url,
        "thumbnail": cover or None,
        "duration": resolved.get("duration") or None,
    }
    return out, info


def _fetch_vk_audio_playlist(
    url: str,
    out_dir: str,
    on_track=None,
    max_tracks: int = 50,
    file_prefix: str = "",
) -> tuple[list[str], list[dict], dict]:
    """Download tracks of a VK audio playlist via the private web API.

    Requires admin-uploaded VK browser cookies (`/cookies`). Returns
    (paths, per-track infos, playlist info); broken tracks are skipped.
    """
    ref = vk_audio_playlist_id(url)
    if not ref:
        raise DownloadError("Not a VK audio playlist URL")
    cookie_file = _cookie_for(url, "vk_audio")
    if not cookie_file:
        raise DownloadError("vk-audio-needs-cookies")
    try:
        cookie = _vk_cookie_header(cookie_file)
    finally:
        if os.path.exists(cookie_file):
            try:
                os.remove(cookie_file)
            except OSError:
                pass
    if not cookie:
        raise DownloadError("vk-audio-needs-cookies")

    client = _VkAudioClient(cookie)
    owner_id = ref["owner_id"]
    playlist_id = ref["playlist_id"]
    access_key = ref.get("access_key")
    meta = _vk_playlist_meta(client, owner_id, playlist_id)
    playlist_title = meta.get("title") or f"VK playlist {owner_id}_{playlist_id}"

    base_params = {
        "owner_id": str(owner_id),
        "album_id": str(playlist_id),
    }
    if access_key:
        base_params["access_key"] = access_key

    tracks: list[dict] = []
    seen: set[str] = set()
    total_count = 0
    offset = 0
    page_size = 100
    while len(tracks) < max_tracks:
        params = dict(base_params)
        params.update({"offset": str(offset), "count": str(page_size)})
        page = client.call("audio.get", params)
        items, count = _vk_page_items(page)
        if offset == 0:
            total_count = count
        if not items:
            break
        for track in items:
            if not isinstance(track, dict):
                continue
            key = _vk_track_key(track)
            if key in seen:
                continue
            seen.add(key)
            if _vk_track_restricted(track):
                continue
            tracks.append(track)
            if len(tracks) >= max_tracks:
                break
        offset += page_size
        if offset >= total_count:
            break
    if not tracks:
        raise DownloadError("VK audio playlist has no downloadable tracks")

    paths: list[str] = []
    infos: list[dict] = []
    errors: list[str] = []
    for idx, track in enumerate(tracks, start=1):
        label = track.get("title") or _vk_track_key(track)
        if on_track:
            try:
                on_track(idx, len(tracks), label)
            except Exception:
                pass
        try:
            path, info = _write_vk_audio_track(
                client,
                track,
                out_dir,
                playlist_url=url,
                playlist_title=playlist_title,
                position=idx,
                file_prefix=file_prefix,
            )
            paths.append(path)
            infos.append(info)
        except DownloadError as e:
            errors.append(f"{label}: {str(e)[:120]}")
            access_log(
                f"vk audio track skipped ({_vk_track_key(track)}): {str(e)[:120]}"
            )
    if not paths:
        detail = errors[-1] if errors else "no downloadable tracks"
        raise DownloadError(f"VK audio playlist failed: {detail}")

    cover = _vk_cover_url(meta)
    info = {
        "id": f"{owner_id}_{playlist_id}",
        "title": playlist_title,
        "webpage_url": url,
        "thumbnail": cover or None,
        "track_count": total_count or len(tracks),
        "downloaded": len(paths),
        "truncated": (
            max(0, total_count - len(tracks))
            if len(tracks) >= max_tracks and total_count > len(tracks)
            else 0
        ),
        "limit": max_tracks,
        "errors": errors,
    }
    return paths, infos, info


_IG_STORY_ITEM_RE = re.compile(
    r"^(https?://(?:www\.)?instagram\.com)/stories/(?!highlights/)[^/?#]+/(\d+)"
)

# Instagram's base-64 alphabet for media shortcodes
_IG_CODE_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"

# Share-sheet links (`instagram.com/share/<token>`): yt-dlp has no extractor
# for them. The token only 302s to the real post for mobile clients — a
# desktop UA gets an error page, and yt-dlp's generic extractor reports the
# redirect target (the site root or a recaptcha page) as "Unsupported URL".
_IG_SHARE_RE = re.compile(
    r"^https?://(?:[a-z0-9-]+\.)*instagram\.com/share/", re.IGNORECASE
)
_IG_POST_PATH_RE = re.compile(r"^/(?:p|reel|reels|tv)/[^/?#]+")
_IG_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
    "Mobile/15E148 Safari/604.1"
)

# Instagram's web API rejects app-session cookies (exports from the phone
# app), while the mobile endpoint accepts them. yt-dlp switches API hosts with
# `app_id=ios`, but keeps sending a desktop User-Agent, which i.instagram.com
# answers with a 404 HTML page — override it for that attempt.
_IG_APP_UA = (
    "Instagram 289.0.0.77.109 (iPhone13,2; iOS 17_0; en_US; en; "
    "scale=3.00; 1170x2532; 314665256)"
)


def _use_ig_app_api(opts: dict) -> None:
    """Make the next Instagram extraction use the mobile API (app sessions)."""
    args = dict(opts.get("extractor_args") or {})
    args["instagram"] = {"app_id": ["ios"]}
    opts["extractor_args"] = args
    headers = dict(opts.get("http_headers") or {})
    headers["User-Agent"] = _IG_APP_UA
    opts["http_headers"] = headers


def _use_ig_web_api(opts: dict) -> None:
    """Undo `_use_ig_app_api` before retrying anonymously on the web API."""
    args = dict(opts.get("extractor_args") or {})
    args.pop("instagram", None)
    if args:
        opts["extractor_args"] = args
    else:
        opts.pop("extractor_args", None)
    headers = dict(opts.get("http_headers") or {})
    if headers.get("User-Agent") == _IG_APP_UA:
        headers.pop("User-Agent")
    if headers:
        opts["http_headers"] = headers
    else:
        opts.pop("http_headers", None)


def _cookie_copy(path: str, suffix: str) -> str:
    """Disposable cookie-file copy for one yt-dlp attempt.

    Instagram's extractor clears the `sessionid` cookie when the web API
    redirects to the login page, and yt-dlp saves the gutted jar back into the
    file it was given. The mobile-API retry needs the original session, so
    every attempt gets its own copy of the pristine file.
    """
    dest = f"{path}.{suffix}"
    try:
        shutil.copyfile(path, dest)
        return dest
    except OSError:
        return path


def _cookie_header(path: str, domains: tuple[str, ...] = ("instagram.com",)) -> str:
    """`Cookie:` header value from a Netscape file for the given host domains."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return _cookie_header_text(f.read(), domains)
    except OSError:
        return ""


def _cookie_header_text(
    data: str, domains: tuple[str, ...] = ("instagram.com",)
) -> str:
    """`Cookie:` header value from Netscape text for the given host domains."""
    pairs: list[str] = []
    for line in (data or "").splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain = parts[0].lstrip(".")
        if any(_domain_matches(domain, d) for d in domains):
            pairs.append(f"{parts[5]}={parts[6]}")
    return "; ".join(pairs)


def _cookie_value_text(
    data: str, name: str, domains: tuple[str, ...] = ("instagram.com",)
) -> str:
    """Value of one cookie from Netscape text (empty when absent)."""
    for line in (data or "").splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7 or parts[5] != name:
            continue
        domain = parts[0].lstrip(".")
        if any(_domain_matches(domain, d) for d in domains):
            return parts[6]
    return ""


def _ig_shortcode_to_pk(code: str) -> int | None:
    n = 0
    try:
        for ch in code:
            n = n * 64 + _IG_CODE_CHARS.index(ch)
    except ValueError:
        return None
    return n or None


def _ig_app_probe(url: str, cookie_file: str) -> tuple[bool, str]:
    """Ask the mobile API for this post with the stored session.

    Returns `(has_media, summary)`. The summary goes to the access log: it
    distinguishes a dead session ("We're sorry…", `login_required`) from a
    post the account is not allowed to see (the audience-gate ruling), which
    yt-dlp's KeyError would otherwise hide.
    """
    m = _IG_POST_PATH_RE.match(urlparse(url).path)
    pk = _ig_shortcode_to_pk(m.group(0).rsplit("/", 1)[-1]) if m else None
    cookie = _cookie_header(cookie_file)
    if not pk:
        return False, "unsupported url"
    if not cookie:
        return False, "no cookies in file"
    try:
        resp = requests.get(
            f"https://i.instagram.com/api/v1/media/{pk}/info/",
            headers={
                "X-IG-App-ID": "124024574287414",
                "X-ASBD-ID": "359341",
                "X-IG-WWW-Claim": "0",
                "Origin": "https://www.instagram.com",
                "Accept": "*/*",
                "Accept-Language": "en-US",
                "User-Agent": _IG_APP_UA,
                "Cookie": cookie,
            },
            timeout=15,
        )
        data = resp.json()
    except Exception as e:
        return False, f"request failed: {str(e)[:100]}"
    if isinstance(data, dict) and data.get("items"):
        return True, f"items={len(data['items'])}"
    if isinstance(data, dict):
        bits = [f"status={resp.status_code}"]
        for key in ("title", "description", "message", "error_title", "error_body", "status", "error_type"):
            if data.get(key):
                bits.append(f"{key}={str(data[key])[:80]!r}")
        return False, " ".join(bits)
    return False, f"status={resp.status_code} non-object"


_IG_WEB_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)

# A signed-in start page embeds the fb_dtsg token; the signed-out page has
# only lsd/av. Instaloader 4.16 uses the same marker for its login check.
_IG_FB_DTSG_RE = re.compile(r'"DTSGInitialData",\[\],\{[^{}]*"token":"([^"]+)"')


def _ig_http_get(
    url: str,
    *,
    headers: dict,
    timeout: int = 15,
    allow_redirects: bool | None = None,
    proxy: str | None = None,
    impersonate: bool = False,
):
    """GET for cookie validation; browser impersonation must stay consistent.

    curl_cffi fills in matching User-Agent and Sec-Ch-Ua headers for its
    impersonation profile, so a caller-supplied User-Agent must be dropped
    or Instagram sees a User-Agent/client-hints mismatch.
    """
    kwargs: dict = {"headers": headers, "timeout": timeout}
    if allow_redirects is not None:
        kwargs["allow_redirects"] = allow_redirects
    if proxy:
        kwargs["proxies"] = {"http": proxy, "https": proxy}
    if impersonate and cffi_requests is not None:
        kwargs["headers"] = {
            k: v for k, v in headers.items() if k.lower() != "user-agent"
        }
        kwargs["impersonate"] = impersonate_target or "chrome"
        return cffi_requests.get(url, **kwargs)
    return requests.get(url, **kwargs)


def _ig_validation_routes() -> list[str | None]:
    """Use configured proxies first; direct VPS probes can get the session revoked."""
    chain = _proxy_chain()
    proxies = [p for p in chain if p]
    return [*proxies, None]


def _ig_web_session_probe(
    cookie: str, csrf: str, proxy: str | None
) -> tuple[bool, str, bool]:
    """Check a browser/WebView session against the signed-in start page.

    Returns `(ok, detail, answered)` where `answered` means Instagram
    actually responded (not a network/proxy failure).
    """
    headers = {
        "X-IG-App-ID": "936619743392459",
        "X-ASBD-ID": "359341",
        "X-IG-WWW-Claim": "0",
        "X-Instagram-AJAX": "1",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://www.instagram.com",
        "Referer": "https://www.instagram.com/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "User-Agent": _IG_WEB_UA,
        "Cookie": cookie,
    }
    if csrf:
        headers["X-CSRFToken"] = csrf
    try:
        resp = _ig_http_get(
            "https://www.instagram.com/",
            headers=headers,
            allow_redirects=False,
            proxy=proxy,
            impersonate=True,
        )
    except Exception as e:
        return False, f"web: {str(e)[:80]}", False
    if resp.status_code in (301, 302, 303, 307, 308):
        location = resp.headers.get("Location") or ""
        set_cookie = str(resp.headers.get("Set-Cookie") or "").lower()
        if "sessionid=deleted" in set_cookie:
            return False, f"web: {resp.status_code} sessionid rejected", True
        target = urlparse(location).path or location
        return (
            False,
            f"web: {resp.status_code} redirect {target[:80]}".strip(),
            True,
        )
    if resp.status_code != 200:
        message = ""
        try:
            payload = resp.json()
            if isinstance(payload, dict):
                message = str(payload.get("message") or "")
        except Exception:
            pass
        return False, f"web: {resp.status_code} {message[:100]}".strip(), True
    if _IG_FB_DTSG_RE.search(getattr(resp, "text", "") or ""):
        return True, "ok", True
    return False, "web: 200 no fb_dtsg (signed out)", True


def _ig_app_session_probe(
    cookie: str, proxy: str | None
) -> tuple[bool, str, bool]:
    """Check a phone-app session against the mobile current-user endpoint."""
    headers = {
        "X-IG-App-ID": "124024574287414",
        "X-ASBD-ID": "359341",
        "X-IG-WWW-Claim": "0",
        "Origin": "https://www.instagram.com",
        "Accept": "*/*",
        "Accept-Language": "en-US",
        "User-Agent": _IG_APP_UA,
        "Cookie": cookie,
    }
    try:
        resp = _ig_http_get(
            "https://i.instagram.com/api/v1/accounts/current_user/",
            headers=headers,
            proxy=proxy,
        )
        payload = resp.json()
    except Exception as e:
        return False, f"app: {str(e)[:80]}", False
    if isinstance(payload, dict) and payload.get("user"):
        return True, "ok", True
    message = payload.get("message") if isinstance(payload, dict) else ""
    return (
        False,
        f"app: {resp.status_code} {str(message or '')[:100]}".strip(),
        True,
    )


def validate_instagram_cookies(cookie_data: str) -> tuple[bool, str]:
    """Check an uploaded Instagram session against both API clients.

    The export may be a browser session (web client) or a phone session
    (mobile client). Since late 2026 the old web `accounts/current_user/`
    API answers 401 require_login even for a live session, so the web probe
    follows Instaloader 4.16: the signed-in www.instagram.com start page
    embeds the `fb_dtsg` token, the signed-out page does not. App-session
    exports still answer the mobile current-user endpoint.

    Requests use browser TLS impersonation (curl_cffi) and prefer the
    configured proxy chain (relay → home) before direct: probing Instagram
    straight from the VPS can make it reject/clear a live sessionid.
    Both clients' verdicts are kept in the failure detail, not just the
    last one.
    """
    cookie = _cookie_header_text(cookie_data)
    if not cookie:
        return False, "no instagram cookies in the file"
    csrf = _cookie_value_text(cookie_data, "csrftoken")
    segments: list[str] = []
    proxy_answered = False
    for proxy in _ig_validation_routes():
        if proxy is None and proxy_answered:
            # A configured proxy reached Instagram and got a definitive
            # verdict; probing direct from the VPS afterwards can make
            # Instagram reject/clear a live sessionid.
            break
        failures: list[str] = []
        ok, detail, answered = _ig_web_session_probe(cookie, csrf, proxy)
        if ok:
            return True, "ok"
        failures.append(detail)
        route_answered = answered
        ok, detail, answered = _ig_app_session_probe(cookie, proxy)
        if ok:
            return True, "ok"
        failures.append(detail)
        route_answered = route_answered or answered
        segment = "; ".join(failures) or "session rejected"
        if proxy:
            segment = f"via {_route_name(proxy)}: {segment}"
            if route_answered:
                proxy_answered = True
        segments.append(segment)
    return False, " | ".join(segments) or "session rejected"


def validate_instagram_platform() -> tuple[bool, str]:
    """Validate the next rotated Instagram slot (manual `/checkcookies`)."""
    path = os.path.join(
        config.output_folder, f"cookiecheck_instagram_{secrets.token_hex(4)}.txt"
    )
    try:
        if not get_global_cookie_file("instagram", path):
            return True, "skip (not loaded)"
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                data = f.read()
        except OSError as e:
            return False, str(e)[:120]
        return validate_instagram_cookies(data)
    finally:
        if os.path.exists(path):
            os.remove(path)



def _ig_share_url(url: str) -> str:
    """Resolve an Instagram share-sheet link to the post/story it points at.

    Best effort: any failure keeps the original URL, so the download fails
    exactly as it did before. One redirect request per share link.
    """
    if not _IG_SHARE_RE.match(url or ""):
        return url
    final = ""
    try:
        resp = requests.head(
            url,
            headers={"User-Agent": _IG_MOBILE_UA},
            timeout=10,
            allow_redirects=True,
        )
        final = resp.url or ""
        resp.close()
        if resp.status_code >= 400:
            resp = requests.get(
                url,
                headers={"User-Agent": _IG_MOBILE_UA},
                timeout=10,
                allow_redirects=True,
                stream=True,
            )
            final = resp.url or ""
            resp.close()
    except Exception as e:
        access_log(f"instagram share link resolve failed: {str(e)[:120]}")
        return url
    path = urlparse(final).path
    if platform_for_url(final) == "instagram" and (
        _IG_POST_PATH_RE.match(path) or path.startswith("/stories/")
    ):
        resolved = canonical_url(final)
        access_log(f"instagram share link resolved: {url} -> {resolved}")
        return resolved
    access_log(f"instagram share link did not resolve to a post: {url} -> {final[:120]}")
    return url


# --- Threads images ---------------------------------------------------------
# Threads renders posts server-side for link-preview crawlers only; logged-out
# browsers get a JS login wall. Same trick as the yt-dlp-threads plugin, but
# for image posts — yt-dlp and gallery-dl both lack Threads support entirely.

_THREADS_CRAWLER_UA = (
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
)
_THREADS_POST_CODE_RE = re.compile(r"/(?:post|t)/([\w-]+)")
_THREADS_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")


# Embedded media a text post can point at, in resolution order (same as the
# yt-dlp plugin). (path under the post, whether the target keeps its own text).
_THREADS_EMBEDDED_PATHS = (
    (("text_post_app_info", "linked_inline_media"), False),
    (("text_post_app_info", "share_info", "reposted_post"), True),
    (("text_post_app_info", "share_info", "quoted_post"), False),
    (("text_post_app_info", "share_info", "quoted_attachment_post"), False),
)


def _threads_posts(html: str) -> list[dict]:
    """Every media-bearing post dict embedded in a Threads crawler page."""
    posts: list[dict] = []

    def collect(obj):
        if isinstance(obj, dict):
            if obj.get("code") and (
                "image_versions2" in obj
                or "carousel_media" in obj
                or "video_versions" in obj
            ):
                posts.append(obj)
            for value in obj.values():
                collect(value)
        elif isinstance(obj, list):
            for value in obj:
                collect(value)

    for block in re.findall(
        r'<script type="application/json"[^>]*>(.*?)</script>', html, re.DOTALL
    ):
        try:
            collect(json.loads(block))
        except (ValueError, TypeError):
            continue
    return posts


def _threads_has_media(post: dict) -> bool:
    carousel = post.get("carousel_media")
    if isinstance(carousel, list) and carousel:
        return True
    if post.get("video_versions") or post.get("video_dash_manifest"):
        return True
    candidates = (post.get("image_versions2") or {}).get("candidates") or []
    return bool(candidates)


def _threads_path(post: dict, path: tuple[str, ...]) -> dict | None:
    current = post
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current if isinstance(current, dict) else None


def _threads_target_post(html: str, code: str | None = None) -> dict | None:
    posts = _threads_posts(html)
    if code:
        return next((p for p in posts if p.get("code") == code), None)
    return next((p for p in posts if _threads_has_media(p)), None)


def _threads_caption(post: dict) -> str:
    caption = (post.get("caption") or {}).get("text") or post.get(
        "accessibility_caption"
    )
    return (caption or "").strip()


def _threads_post_media(
    html: str, code: str | None = None
) -> tuple[list[dict], str]:
    """Media items + post text of a Threads post from its crawler page.

    Each item is {"kind": "photo"|"video", "url"}: carousel items keep their
    order (a post can mix photos and videos). Largest rendition per item.
    The target post is selected by shortcode — pages embed many posts. When
    the post itself has no media, embedded media (linked reel, repost, quote
    or quoted attachment) is resolved the same way the yt-dlp plugin does.
    """
    target = _threads_target_post(html, code)
    if target is None:
        return [], ""

    media_source = target
    take_embedded_caption = False
    if not _threads_has_media(target):
        for path, take_caption in _THREADS_EMBEDDED_PATHS:
            candidate = _threads_path(target, path)
            if candidate is None:
                continue
            if take_caption and not _threads_has_media(candidate):
                # A repost is the original post wholesale and may itself be
                # a text post with a linked reel.
                for inner_path, inner_take in _THREADS_EMBEDDED_PATHS:
                    inner = _threads_path(candidate, inner_path)
                    if inner is not None and _threads_has_media(inner):
                        candidate, take_caption = inner, inner_take
                        break
            if _threads_has_media(candidate):
                media_source = candidate
                take_embedded_caption = take_caption
                break
        else:
            return [], _threads_caption(target)

    media_items = media_source.get("carousel_media")
    if not isinstance(media_items, list) or not media_items:
        media_items = [media_source]

    items: list[dict] = []
    seen: set[str] = set()

    def best_url(candidates: list) -> str | None:
        candidates = [c for c in candidates if isinstance(c, dict) and c.get("url")]
        if not candidates:
            return None
        best = max(
            candidates, key=lambda c: (c.get("width") or 0) * (c.get("height") or 0)
        )
        path = best["url"].split("?")[0]
        if path in seen:
            return None
        seen.add(path)
        return best["url"]

    for media in media_items:
        video_url = best_url(media.get("video_versions") or [])
        if video_url:
            items.append({"kind": "video", "url": video_url})
            continue
        photo_url = best_url((media.get("image_versions2") or {}).get("candidates") or [])
        if photo_url:
            items.append({"kind": "photo", "url": photo_url})

    caption = (
        _threads_caption(media_source if take_embedded_caption else target)
        or _threads_caption(media_source)
    )
    return items, caption


def _threads_quote_unavailable(html: str, code: str | None = None) -> bool:
    """True when the post shows a quoted attachment that is not available.

    Threads returns ``quoted_attachment_post_unavailable: true`` with no
    embedded object when the original post was deleted, is private, or is
    restricted to logged-in viewers. There is nothing else to download.
    """
    target = _threads_target_post(html, code)
    if target is None or _threads_has_media(target):
        return False
    tpa = target.get("text_post_app_info") or {}
    share = tpa.get("share_info") or {}
    if not share.get("quoted_attachment_post_unavailable"):
        return False
    for path, _ in _THREADS_EMBEDDED_PATHS:
        if path[-1] == "quoted_attachment_post":
            continue
        candidate = _threads_path(target, path)
        if candidate is not None and _threads_has_media(candidate):
            return False
    return True


def _threads_quote_unavailable_at(
    url: str, cookie_file: str | None = None
) -> bool:
    """Fetch the Threads page and check for an unavailable quoted attachment."""
    try:
        page = _threads_page_get(url, cookie_file)
    except Exception as e:
        access_log(f"threads page fetch failed: {str(e)[:120]}")
        return False
    m = _THREADS_POST_CODE_RE.search(page.url)
    return _threads_quote_unavailable(page.text, m.group(1) if m else None)


# The web GraphQL query behind a Threads permalink page is a persisted query
# (doc_id + the experiment flags baked into the JS bundle). The crawler SSR
# page omits quoted attachments hidden from logged-out viewers even when a
# session cookie is sent, so authenticated fallback asks the web GraphQL
# endpoint directly. Keep the provider names in sync with the current web app.
_THREADS_TARGET_DOC_ID = "29775990412032350"
_THREADS_TARGET_PROVIDERS = (
    "BarcelonaHasCommunityPermalinkPivots",
    "BarcelonaHasPodcastV2Consumption",
    "BarcelonaHasPodcastV2Production",
    "BarcelonaHasInsightsPermalinkUFI",
    "BarcelonaIsLoggedIn",
    "BarcelonaShouldShowFediverseM1Features",
    "BarcelonaHasDearAlgoConsumption",
    "BarcelonaHasMetaAiContentAttachments",
    "BarcelonaHasMWRConsumption",
    "BarcelonaShouldFetchPostAuthorFullName",
    "BarcelonaMessagesHasLiveChatMessaging",
    "BarcelonaHasEventBadge",
    "BarcelonaHasAMAConsumption",
    "BarcelonaMessagingHasMetaAIBot",
    "BarcelonaHasMembersOnlyReplyConsumption",
    "BarcelonaQuotedPostParentCaptionEnabled",
    "BarcelonaHasNativeIGVideos",
    "BarcelonaIsSearchDiscoveryEnabled",
    "BarcelonaHasCommunities",
    "BarcelonaHasCommunityHovercards",
    "BarcelonaHasGameScoreShare",
    "BarcelonaHasMiddlemistConsumption",
    "BarcelonaHasPublicViewCountCard",
    "BarcelonaHasRankedLists",
    "BarcelonaHasCommunityEntityCard",
    "BarcelonaHasCommunityIntroCard",
    "BarcelonaHasCommunityChampionCard",
    "BarcelonaHasCommunityFounderCard",
    "BarcelonaHasScorecardCommunity",
    "BarcelonaHasSportTeamAllegianceCard",
    "BarcelonaHasStitchedAttachment",
    "BarcelonaHasMessaging",
    "BarcelonaHasProfileUpdatePost",
    "BarcelonaHasLiveChatHostlessUI",
    "BarcelonaHasLiveChatCardRedesign",
    "BarcelonaHasThreadsFriendsApplication",
    "BarcelonaHasSpoilersDwell",
    "BarcelonaOptionalCookiesEnabled",
    "BarcelonaHasUnseenReplies",
    "BarcelonaHasWebFavicons",
    "BarcelonaIsCrawler",
    "BarcelonaHasDearAlgoWebProduction",
    "BarcelonaHasCommunityTopContributors",
    "BarcelonaIsDesktop",
    "BarcelonaHasTopLevelSaveButton",
    "BarcelonaHasUFINotInterested",
    "BarcelonaHasReactionsUFI",
    "BarcelonaHasCustomLikesConsumption",
    "BarcelonaHasReactionsWebRollout",
    "BarcelonaHasReactionsConsumption",
    "BarcelonaHasViewerReplied",
    "BarcelonaHasPrivateRepliesDeprecation",
    "BarcelonaHasGhostPostEmojiActivation",
    "BarcelonaHasGhostPostProduction",
    "BarcelonaHasKeyboardShortcuts",
    "BarcelonaHasNewsletterLinkPreview",
    "BarcelonaHasMiddlemistCreation",
    "BarcelonaIsLoggedOutShareTestEnabled",
    "BarcelonaHasAdditionalLikeCount",
    "BarcelonaHasPodcastTranscriptConsumption",
    "BarcelonaHasInsightsMetricShareCard",
    "BarcelonaHasPublicViewCountShareCard",
    "BarcelonaHasScorecardReminder",
    "BarcelonaShouldShowFediverseM075Features",
    "BarcelonaIsInternalUser",
)


def _threads_load_cookies(session, path: str) -> None:
    """Load matching Netscape cookies into a requests session."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            data = f.read()
    except OSError:
        return
    domains = ("threads.com", "threads.net", "instagram.com")
    for line in data.splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain = parts[0].lstrip(".")
        if not any(_domain_matches(domain, d) for d in domains):
            continue
        try:
            session.cookies.set(parts[5], parts[6], domain=parts[0], path=parts[2])
        except Exception:
            continue


def _fetch_threads_graphql_media(
    url: str, cookie_file: str | None = None
) -> tuple[list[dict], str]:
    """Fetch a Threads post via the web GraphQL API with stored cookies.

    Returns (media items, caption). Empty when no usable cookies are loaded
    or the page/API answers without media. The crawler HTML does not include
    login-only quoted attachments, so this is the authenticated fallback.
    """
    temp_cookie = None
    if cookie_file is None:
        temp_cookie = _cookie_for(url, "threads_gql")
        cookie_file = temp_cookie
    if not cookie_file:
        return [], ""
    if not _threads_cookie_header(cookie_file):
        if temp_cookie and os.path.exists(temp_cookie):
            try:
                os.remove(temp_cookie)
            except OSError:
                pass
        return [], ""
    session = requests.Session()
    session.headers.update(
        {"User-Agent": _IG_MOBILE_UA, "Accept-Language": "en-US,en;q=0.9"}
    )
    _threads_load_cookies(session, cookie_file)
    try:
        try:
            page = session.get(url, timeout=30, allow_redirects=True)
            page.raise_for_status()
        except Exception as e:
            access_log(f"threads graphql page fetch failed: {str(e)[:120]}")
            return [], ""
        html = page.text
        post_id = None
        m = re.search(r'"post_id":"(\d+)"', html)
        if m:
            post_id = m.group(1)
        if not post_id:
            code_m = _THREADS_POST_CODE_RE.search(page.url)
            if code_m:
                pk = _ig_shortcode_to_pk(code_m.group(1))
                post_id = str(pk) if pk else None
        lsd_m = re.search(r'"LSD",\[\],\{"token":"([^"]+)"', html)
        if not post_id or not lsd_m:
            access_log("threads graphql: page shell has no post_id/lsd")
            return [], ""
        app_m = re.search(r'X-IG-App-ID":"(\d+)"', html)
        app_id = app_m.group(1) if app_m else "1412234116260832"
        parsed = urlparse(page.url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        variables = {"postID": post_id}
        for pv in _THREADS_TARGET_PROVIDERS:
            variables[
                f"__relay_internal__pv__{pv}relayprovider"
            ] = False
        form = {
            "av": "0",
            "__user": "0",
            "__a": "1",
            "__req": "1",
            "lsd": lsd_m.group(1),
            "__comet_req": "122",
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": "BarcelonaPostPageTargetQuery",
            "variables": json.dumps(variables),
            "server_timestamps": "true",
            "doc_id": _THREADS_TARGET_DOC_ID,
        }
        headers = {
            "X-IG-App-ID": app_id,
            "X-FB-LSD": lsd_m.group(1),
            "X-ASBD-ID": "359341",
            "X-IG-WWW-Claim": "0",
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": origin,
            "Referer": page.url,
            "X-FB-Friendly-Name": "BarcelonaPostPageTargetQuery",
            "Accept": "*/*",
        }
        try:
            resp = session.post(
                f"{origin}/api/graphql/",
                data=form,
                headers=headers,
                timeout=30,
            )
            payload = resp.json()
        except Exception as e:
            access_log(f"threads graphql request failed: {str(e)[:120]}")
            return [], ""
        media = (payload.get("data") or {}).get("media")
        if not isinstance(media, dict) or not media:
            errs = payload.get("errors") or []
            if errs:
                access_log(
                    f"threads graphql error: {str(errs[0].get('message'))[:120]}"
                )
            else:
                access_log("threads graphql: no media in response")
            return [], ""
        code = media.get("code") or (
            _THREADS_POST_CODE_RE.search(page.url).group(1)
            if _THREADS_POST_CODE_RE.search(page.url)
            else None
        )
        synthetic = (
            '<script type="application/json">'
            + json.dumps({"media": media}, ensure_ascii=False)
            + "</script>"
        )
        return _threads_post_media(synthetic, code)
    finally:
        if temp_cookie and os.path.exists(temp_cookie):
            try:
                os.remove(temp_cookie)
            except OSError:
                pass


def _download_threads_items(items: list[dict], out_dir: str, token: int) -> list[str]:
    """Download parsed items in carousel order. Returns file paths."""
    headers = {"User-Agent": _THREADS_CRAWLER_UA}
    files: list[str] = []
    for i, item in enumerate(items, start=1):
        url = item["url"]
        if item["kind"] == "video":
            ext = ".mp4"
        else:
            ext = os.path.splitext(urlparse(url).path)[1].lower()
            if ext not in _THREADS_IMAGE_EXTS:
                ext = ".jpg"
        dest = os.path.join(out_dir, f"{token}_{i}{ext}")
        try:
            r = requests.get(
                url,
                headers={**headers, "Referer": "https://www.threads.com/"},
                timeout=120,
            )
            r.raise_for_status()
            with open(dest, "wb") as f:
                f.write(r.content)
            files.append(dest)
        except Exception as e:
            access_log(f"threads media download failed: {str(e)[:100]}")
    access_log(f"threads media: {len(files)}/{len(items)} downloaded")
    return files


_THREADS_COOKIE_DOMAINS = ("threads.com", "threads.net", "instagram.com")


def _threads_cookie_header(cookie_file: str | None) -> str:
    if not cookie_file:
        return ""
    return _cookie_header(cookie_file, _THREADS_COOKIE_DOMAINS)


def _threads_page_get(url: str, cookie_file: str | None = None):
    """Fetch a Threads crawler page, optionally authenticated with cookies."""
    temp_cookie = None
    if cookie_file is None:
        temp_cookie = _cookie_for(url, "threads_page")
        cookie_file = temp_cookie
    headers = {"User-Agent": _THREADS_CRAWLER_UA}
    try:
        cookie = _threads_cookie_header(cookie_file)
        if cookie:
            headers["Cookie"] = cookie
        page = requests.get(url, headers=headers, timeout=30)
        page.raise_for_status()
        return page
    finally:
        if temp_cookie and os.path.exists(temp_cookie):
            try:
                os.remove(temp_cookie)
            except OSError:
                pass


def _fetch_threads_images(
    url: str, out_dir: str, token: int, cookie_file: str | None = None
) -> tuple[list[str], str]:
    """Download a Threads post's media (single or carousel).

    Returns (paths, post text) — the text becomes the caption.
    """
    try:
        page = _threads_page_get(url, cookie_file)
    except Exception as e:
        access_log(f"threads page fetch failed: {str(e)[:120]}")
        return [], ""
    m = _THREADS_POST_CODE_RE.search(page.url)
    items, caption = _threads_post_media(page.text, m.group(1) if m else None)
    return _download_threads_items(items, out_dir, token), caption


def _fetch_threads_carousel(
    url: str, out_dir: str, token: int, cookie_file: str | None = None
) -> tuple[list[str], str]:
    """Download a Threads *carousel* post's media (photos and videos mixed).

    Returns ([], "") for ordinary single-media posts — those go through the
    regular video/image paths.
    """
    try:
        page = _threads_page_get(url, cookie_file)
    except Exception as e:
        access_log(f"threads page fetch failed: {str(e)[:120]}")
        return [], ""
    m = _THREADS_POST_CODE_RE.search(page.url)
    items, caption = _threads_post_media(page.text, m.group(1) if m else None)
    if len(items) < 2:
        return [], ""
    return _download_threads_items(items, out_dir, token), caption


def _ig_story_url(url: str) -> str:
    """Rewrite Instagram story-item links to plain /p/ links.

    The story-tray API yt-dlp uses for /stories/<user>/<id> demands a matching
    app identity and answers "You need to log in to access this content" even
    with valid cookies — but a story item is an ordinary media object: its
    shortcode is just the numeric media id in Instagram's base-64 alphabet,
    and /p/<code>/ extraction goes through media/<id>/info/, which works fine.
    Highlight links are left alone — highlight ids are not media ids.
    """
    m = _IG_STORY_ITEM_RE.match(url or "")
    if not m:
        return url
    code = encode_base_n(int(m.group(2)), table=_IG_CODE_CHARS)
    return f"{m.group(1)}/p/{code}/"


def _ig_carousel_files(info: dict, files: list[str]) -> list[str]:
    """Album files for an Instagram carousel playlist, in carousel order.

    yt-dlp downloads the video items (named `{token}_{index}` thanks to the
    playlist-index outtmpl) and keeps image items in the playlist without
    formats; their photos are fetched here from the extractor's thumbnails
    (the largest candidates are the originals).
    """
    entries = info.get("entries") or []
    if len(entries) < 2 or not files:
        return []
    out_dir = os.path.dirname(files[0])
    token = os.path.basename(files[0]).split("_")[0]
    by_index: dict[int, str] = {}
    for path in files:
        tail = os.path.splitext(os.path.basename(path))[0].rsplit("_", 1)[-1]
        if tail.isdigit():
            by_index[int(tail)] = path
    album: list[str] = []
    for idx, entry in enumerate(entries, start=1):
        if entry.get("formats"):
            path = by_index.get(idx)
            if path:
                album.append(path)
            continue
        thumbs = [t for t in (entry.get("thumbnails") or []) if t.get("url")]
        if not thumbs:
            continue
        best = max(
            thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0)
        )
        dest = os.path.join(out_dir, f"{token}_{idx}.jpg")
        try:
            r = requests.get(best["url"], timeout=60)
            r.raise_for_status()
            with open(dest, "wb") as f:
                f.write(r.content)
            album.append(dest)
        except Exception as e:
            access_log(f"instagram carousel photo failed: {str(e)[:100]}")
    return album


def _promote_post_caption(info: dict) -> None:
    """Use the post's caption text as the title for Threads/Instagram.

    Threads' plugin caps the title at the first line (72 chars, cut
    mid-word); Instagram's title is just "Video by <user>". The real post
    text lives in `description` — that is what people want as the caption.
    """
    full = info.get("description")
    if not full:
        return
    info["title"] = full
    for download in info.get("requested_downloads") or []:
        download["title"] = full


def _is_partial_download(name: str) -> bool:
    """True for yt-dlp work files that must never be delivered.

    A `.part` file is an in-progress download: yt-dlp leaves it behind when
    it aborts a stream (a download resumed past `max_filesize` is aborted on
    the retry even though the first attempt was nearly complete) and then
    still returns the info dict normally. `.ytdl` is the fragment state and
    `.temp.`/`.fs.mp4` are merger/remux scratch files.
    """
    lowered = name.lower()
    return (
        lowered.endswith((".part", ".ytdl"))
        or ".temp." in lowered
        or lowered.endswith(".fs.mp4")
    )


def _fetch_media_files(
    url: str,
    on_progress=None,
    on_route=None,
    on_stage=None,
    max_height: int | None = None,
    audio: bool = False,
) -> tuple[list[str], dict | None, str]:
    """Download `url` into the output folder. Returns (paths, info, route).

    `audio=True` downloads the soundtrack only (best audio → mp3 with tags)
    instead of a video — the inline "Audio only" result starts this way.
    """
    if vk_audio_playlist_id(url):
        # VK audio playlists are PM-only: guest/inline delivery is one message
        # per query, so a multi-track playlist cannot be delivered there
        raise DownloadError("vk-audio-playlist-pm-only")
    if yamusic_album_id(url):
        # albums are a PM-only feature: guest/inline delivery is one message
        # per query, so an album cannot be delivered there
        raise DownloadError("yamusic-album-pm-only")
    if yamusic_playlist_id(url):
        # same for playlists: multi-track lists need the PM delivery flow
        raise DownloadError("yamusic-playlist-pm-only")
    if yamusic_track_id(url):
        path, info = _fetch_yamusic_track(url, config.output_folder)
        return [path], info, "direct"
    url = _ig_story_url(_ig_share_url(url))
    is_instagram = platform_for_url(url) == "instagram"
    token = round(time.time() * 1000)
    # Guest/inline jobs are capped at guest_maxsize; pass that to the format
    # selector too, or it picks a pair whose total exceeds the cap and yt-dlp
    # aborts the stream halfway through.
    max_size = min(max_filesize, guest_maxsize)
    ydl_opts = _build_ydl_opts(
        token,
        "ba/b"
        if audio
        else functools.partial(
            _select_format, max_height=max_height, max_size=max_size
        ),
        max_size,
        audio=audio,
        on_stage=on_stage,
    )
    if on_progress or on_stage:
        phases: dict[str, tuple[int, int]] = {}

        def _hook(d):
            status = d.get("status")
            if status == "downloading" and on_progress:
                # aggregate across phases (video and audio come separately)
                fname = d.get("filename") or d.get("tmpfilename") or "part"
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                phases[fname] = (d.get("downloaded_bytes") or 0, total)
                done_all = sum(v[0] for v in phases.values())
                total_all = sum(v[1] for v in phases.values())
                if not total_all:
                    return
                perc = min(100, int(done_all * 100 / total_all))
                moon, bar = _moon_bar(perc)
                on_progress(
                    perc, moon, bar, (d.get("info_dict") or {}).get("title") or ""
                )
            elif status == "started" and d.get("postprocessor") and on_stage:
                on_stage("merging")

        ydl_opts["progress_hooks"] = [_hook]
    # Public Instagram posts extract anonymously; its burner sessions are a
    # fallback only. Authenticated automated calls get the account flagged
    # ("we suspect automatic behaviour"), so try without cookies first.
    cookie_file = None
    cookie_copies: list[str] = []
    if not is_instagram:
        cookie_file = _cookie_for(url, "tunnel")
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file
    try:
        chain = _proxy_chain()
        info = None
        used_route = "direct"
        last_err: Exception | None = None
        tried_app_api = False
        for idx, proxy in enumerate(chain):
            if on_route:
                try:
                    on_route(idx, proxy)
                except Exception:
                    pass
            retried_with_cookies = False
            while True:
                try:
                    opts = dict(ydl_opts)
                    if proxy:
                        opts["proxy"] = proxy
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        info = ydl.extract_info(url, download=True)
                    used_route = _route_name(proxy)
                    last_err = None
                    break
                except Exception as e:
                    last_err = e
                    if is_instagram:
                        if (
                            not retried_with_cookies
                            and not opts.get("cookiefile")
                            and _is_auth_error(e)
                        ):
                            # anonymous extraction is blocked — only now touch
                            # the burner cookies (public posts need none)
                            retried_with_cookies = True
                            cookie_file = _cookie_for(url, "tunnel")
                            if cookie_file:
                                access_log(
                                    "instagram anonymous extraction failed — "
                                    "retrying with cookies"
                                )
                                web_cookie = _cookie_copy(cookie_file, "web")
                                if web_cookie != cookie_file:
                                    cookie_copies.append(web_cookie)
                                ydl_opts["cookiefile"] = web_cookie
                                for leftover in os.listdir(config.output_folder):
                                    if leftover.startswith(str(token)):
                                        os.remove(
                                            os.path.join(config.output_folder, leftover)
                                        )
                                continue
                        if (
                            opts.get("cookiefile")
                            and _is_ig_cookie_probe_error(e)
                        ):
                            if not tried_app_api:
                                # the stored session is an app session: the
                                # web media-info call rejects it, the mobile
                                # API may accept it — probe it first so the
                                # log says *why* if it fails too (a dead
                                # session makes yt-dlp crash on `items`)
                                tried_app_api = True
                                ok, summary = (
                                    _ig_app_probe(url, cookie_file)
                                    if cookie_file
                                    else (False, "no cookie file")
                                )
                                access_log(
                                    f"instagram app API probe ({'ok' if ok else 'fail'}): "
                                    f"{summary}"
                                )
                                _use_ig_app_api(ydl_opts)
                                app_cookie = (
                                    _cookie_copy(cookie_file, "app")
                                    if cookie_file
                                    else None
                                )
                                if app_cookie and app_cookie != cookie_file:
                                    cookie_copies.append(app_cookie)
                                if app_cookie:
                                    ydl_opts["cookiefile"] = app_cookie
                                access_log(
                                    "instagram web API rejected the cookies — "
                                    "retrying with the app API"
                                )
                                for leftover in os.listdir(config.output_folder):
                                    if leftover.startswith(str(token)):
                                        os.remove(
                                            os.path.join(config.output_folder, leftover)
                                        )
                                continue
                            access_log(
                                "instagram rejected the cookies on both APIs — "
                                "retrying without cookies"
                            )
                            _use_ig_web_api(ydl_opts)
                            ydl_opts.pop("cookiefile", None)
                            for leftover in os.listdir(config.output_folder):
                                if leftover.startswith(str(token)):
                                    os.remove(
                                        os.path.join(config.output_folder, leftover)
                                    )
                            continue
                        if tried_app_api and opts.get("cookiefile"):
                            # the app API answered (dead session / login wall):
                            # restore the web extractor and go anonymous
                            access_log(
                                f"instagram app API attempt failed: {str(e)[:100]}"
                            )
                            _use_ig_web_api(ydl_opts)
                            ydl_opts.pop("cookiefile", None)
                            for leftover in os.listdir(config.output_folder):
                                if leftover.startswith(str(token)):
                                    os.remove(
                                        os.path.join(config.output_folder, leftover)
                                    )
                            continue
                    break

            if last_err is None:
                break
            if not _is_auth_error(last_err):
                raise last_err
            access_log(
                f"attempt via {proxy or 'direct'} failed: {str(last_err)[:100]}"
            )
            for leftover in os.listdir(config.output_folder):
                if leftover.startswith(str(token)):
                    os.remove(os.path.join(config.output_folder, leftover))
        if last_err is not None:
            if (
                platform_for_url(url) == "threads"
                and _is_text_only_post_error(last_err)
                and not audio
            ):
                # Logged-in quoted media is absent from the crawler page;
                # try the authenticated web GraphQL query before giving up.
                items, caption_title = _fetch_threads_graphql_media(
                    url, cookie_file
                )
                if items:
                    files = _download_threads_items(
                        items, config.output_folder, token
                    )
                    if files:
                        return files, {"title": caption_title}, used_route
                if _threads_quote_unavailable_at(url, cookie_file):
                    raise DownloadError(
                        "threads-quoted-post-unavailable"
                        if _threads_cookie_header(cookie_file)
                        else "threads-quoted-post-needs-cookies"
                    )
            raise last_err
        if info and platform_for_url(url) in ("threads", "instagram"):
            _promote_post_caption(info)
        files = [
            os.path.join(config.output_folder, name)
            for name in os.listdir(config.output_folder)
            if name.startswith(str(token)) and not _is_partial_download(name)
        ]
        return files, info, used_route
    finally:
        for path in [cookie_file, *cookie_copies]:
            if path and os.path.exists(path):
                os.remove(path)


def _is_no_video_error(e: Exception) -> bool:
    err = str(e).lower()
    return any(
        p in err
        for p in (
            "no video could be found",
            "there is no video",
            "no video formats found",
            "no video found",
            "no downloadable video",
        )
    )


def _is_text_only_post_error(e: Exception) -> bool:
    """True when a Threads post carries no media at all (text-only).

    The plugin's no-video message also covers image posts and image-only
    carousels, which still need the image fallback; the `text-only or
    unsupported` marker is emitted only when there is nothing to fetch.
    """
    return "text-only or unsupported" in str(e).lower()

