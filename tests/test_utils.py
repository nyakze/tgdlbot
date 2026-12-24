"""Tests for small helpers: size/ETA formatting, cache keys, URL extraction,
route naming and queue priority classification."""

from urllib.parse import quote

import pytest

import formatting
import main
import media
import storage
from conftest import make_message
from strings import t


GOOGLE_SHARE_YT = (
    "https://www.google.com/url?sa=i&source=web&rct=j&"
    "url=https://www.youtube.com/watch?v%3De74iBBzHmGU"
    "&ved=2ahUKEwjr14T5zryYAxUDQ_EDHbIMNEEQms4VegYIAggvEA4"
    "&opi=89978449&cd&psig=AOvVaw0lWeaziieJsDzv74okM9HN"
    "&ust=1796572152747000"
)


# ---------------------------------------------------------------------------
# _fmt_bytes
# ---------------------------------------------------------------------------

def test_fmt_bytes():
    assert formatting._fmt_bytes(0) == "0 B"
    assert formatting._fmt_bytes(512) == "512 B"
    assert formatting._fmt_bytes(2048) == "2.0 KB"
    assert formatting._fmt_bytes(5 * 1024**2) == "5.0 MB"
    assert formatting._fmt_bytes(3 * 1024**3) == "3.0 GB"


# ---------------------------------------------------------------------------
# _fmt_eta
# ---------------------------------------------------------------------------

def test_fmt_eta():
    assert formatting._fmt_eta(5) == t("eta_s", n=5)
    assert formatting._fmt_eta(120) == t("eta_m", n=2)
    assert formatting._fmt_eta(7200) == t("eta_h", n=2.0)
    assert formatting._fmt_eta(-3) == t("eta_s", n=0)  # clamped


# ---------------------------------------------------------------------------
# _cache_key
# ---------------------------------------------------------------------------

def test_cache_key_youtube_by_id():
    assert (
        storage._cache_key("https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=x")
        == "youtube:dQw4w9WgXcQ"
    )
    assert (
        storage._cache_key("https://youtu.be/abc123DEF_-?si=tracking")
        == "youtube:abc123DEF_-"
    )


def test_cache_key_strips_tracking_params():
    assert (
        storage._cache_key("https://example.com/watch?utm_source=x&b=2")
        == "example.com/watch?b=2"
    )
    assert (
        storage._cache_key("https://example.com/watch?fbclid=zz&a=1")
        == "example.com/watch?a=1"
    )
    assert (
        storage._cache_key("https://www.facebook.com/share/r/abc?mibextid=wwXIfr")
        == "www.facebook.com/share/r/abc"
    )


def test_cache_key_keeps_meaningful_query():
    assert (
        storage._cache_key("https://example.com/watch?a=1&b=2")
        == "example.com/watch?a=1&b=2"
    )


def test_cache_key_queryless_hosts_drop_query():
    assert (
        storage._cache_key("https://www.tiktok.com/@u/video/1?is_from_webapp=1")
        == "www.tiktok.com/@u/video/1"
    )


def test_cache_key_strips_trailing_slash():
    assert storage._cache_key("https://example.com/watch/") == "example.com/watch"


# ---------------------------------------------------------------------------
# _extract_url
# ---------------------------------------------------------------------------

def test_extract_url():
    assert (
        main._extract_url("get https://youtu.be/abc123DEF please")
        == "https://youtu.be/abc123DEF"
    )
    assert main._extract_url("no links here") is None
    assert main._extract_url(None) is None
    # share junk is stripped before the URL is used anywhere
    assert (
        main._extract_url("https://music.yandex.ru/album/1/track/2?utm_medium=copy_link&ref_id=abc")
        == "https://music.yandex.ru/album/1/track/2"
    )


def test_extract_url_unwraps_google_share_link():
    assert (
        main._extract_url("look " + GOOGLE_SHARE_YT)
        == "https://www.youtube.com/watch?v=e74iBBzHmGU"
    )


# ---------------------------------------------------------------------------
# unwrap_redirect_url (share wrappers)
# ---------------------------------------------------------------------------

def test_unwrap_google_share_link_to_youtube():
    assert (
        storage.unwrap_redirect_url(GOOGLE_SHARE_YT)
        == "https://www.youtube.com/watch?v=e74iBBzHmGU"
    )


def test_unwrap_google_encoded_target_any_tld():
    wrapped = (
        "https://www.google.ru/url?q="
        "https%3A%2F%2Fyoutu.be%2Fabc123DEF%3Fsi%3Dtracking&sa=U"
    )
    assert (
        storage.unwrap_redirect_url(wrapped)
        == "https://youtu.be/abc123DEF?si=tracking"
    )


def test_unwrap_facebook_vk_youtube_wrappers():
    assert storage.unwrap_redirect_url(
        "https://l.facebook.com/l.php"
        "?u=https%3A%2F%2Fwww.instagram.com%2Freel%2Fabc%2F&h=AT1"
    ) == "https://www.instagram.com/reel/abc/"
    assert storage.unwrap_redirect_url(
        "https://vk.com/away.php?to=https%3A%2F%2Fvimeo.com%2F123&cc_key="
    ) == "https://vimeo.com/123"
    assert storage.unwrap_redirect_url(
        "https://www.youtube.com/redirect"
        "?event=video_description&q=https%3A%2F%2Fexample.com%2Fx"
    ) == "https://example.com/x"


def test_unwrap_nested_wrappers():
    target = "https://www.youtube.com/watch?v=e74iBBzHmGU"
    mid = "https://www.youtube.com/redirect?q=" + quote(target, safe="")
    outer = "https://l.facebook.com/l.php?u=" + quote(mid, safe="")
    assert storage.unwrap_redirect_url(outer) == target


@pytest.mark.parametrize(
    "url",
    [
        "https://www.google.com/search?q=https%3A%2F%2Fyoutube.com%2Fwatch%3Fv%3Dx",
        "https://www.google.com/url?sa=i",  # no target parameter
        "https://www.google.com/url?url=javascript%3Aalert(1)",
        "https://example.com/watch?url=https%3A%2F%2Fyoutube.com%2Fwatch%3Fv%3Dx",
    ],
)
def test_unwrap_leaves_plain_urls_alone(url):
    assert storage.unwrap_redirect_url(url) == url


def test_unwrap_ignores_self_reference():
    url = (
        "https://www.google.com/url?url="
        "https%3A%2F%2Fwww.google.com%2Furl%3Furl%3D"
        "https%253A%252F%252Fexample.com"
    )
    assert storage.unwrap_redirect_url(url) == url


# ---------------------------------------------------------------------------
# canonical_url (tracking junk removal)
# ---------------------------------------------------------------------------

def test_canonical_url_strips_tracking():
    assert (
        storage.canonical_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=x&si=abc")
        == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    )
    assert (
        storage.canonical_url("https://www.facebook.com/share/r/abc?mibextid=wwXIfr")
        == "https://www.facebook.com/share/r/abc"
    )


def test_canonical_url_keeps_meaningful_query_drops_fragment():
    assert (
        storage.canonical_url("https://example.com/watch?a=1&b=2#section")
        == "https://example.com/watch?a=1&b=2"
    )
    # queryless hosts: the whole query is noise
    assert (
        storage.canonical_url("https://www.tiktok.com/@u/video/1?is_from_webapp=1")
        == "https://www.tiktok.com/@u/video/1"
    )


def test_canonical_url_is_idempotent_and_safe():
    u = "https://music.yandex.ru/album/1/track/2?utm_medium=copy_link"
    assert storage.canonical_url(storage.canonical_url(u)) == storage.canonical_url(u)
    assert storage.canonical_url("") == ""
    assert storage.canonical_url(None) is None


def test_canonical_url_unwraps_share_link():
    expected = "https://www.youtube.com/watch?v=e74iBBzHmGU"
    assert storage.canonical_url(GOOGLE_SHARE_YT) == expected
    assert storage.canonical_url(storage.canonical_url(GOOGLE_SHARE_YT)) == expected


def test_cache_key_unwraps_share_link():
    assert storage._cache_key(GOOGLE_SHARE_YT) == "youtube:e74iBBzHmGU"


# ---------------------------------------------------------------------------
# alternative / embed-fixer links (fixupx, vxtiktok, kkinstagram, ...)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://fixupx.com/jack/status/20", "https://x.com/jack/status/20"),
        (
            "https://www.fixupx.com/jack/status/20?s=20",
            "https://x.com/jack/status/20",
        ),
        ("https://fxtwitter.com/jack/status/20", "https://x.com/jack/status/20"),
        ("https://vxtwitter.com/jack/status/20", "https://x.com/jack/status/20"),
        (
            "https://twittpr.com/i/status/2131606761652068482/video/1",
            "https://x.com/i/status/2131606761652068482/video/1",
        ),
        (
            "https://kkinstagram.com/p/CxYzAbCdEfG/",
            "https://instagram.com/p/CxYzAbCdEfG/",
        ),
        (
            "https://eeinstagram.com/reel/CxYzAbCdEfG/",
            "https://instagram.com/reel/CxYzAbCdEfG/",
        ),
        (
            "https://www.vxtiktok.com/@u/video/1?is_from_webapp=1",
            "https://tiktok.com/@u/video/1",
        ),
        (
            "https://rxddit.com/r/aww/comments/1abc/test/",
            "https://reddit.com/r/aww/comments/1abc/test/",
        ),
        (
            "https://fxbsky.app/profile/bsky.app/post/3kabc",
            "https://bsky.app/profile/bsky.app/post/3kabc",
        ),
        (
            "https://www.fxbsky.app/profile/bsky.app/post/3kabc",
            "https://bsky.app/profile/bsky.app/post/3kabc",
        ),
        ("https://phixiv.net/artworks/123456", "https://pixiv.net/artworks/123456"),
    ],
)
def test_alternate_links_normalize_to_platform(url, expected):
    assert storage.canonical_url(url) == expected


def test_alternate_links_share_cache_key_with_platform():
    assert storage._cache_key("https://fixupx.com/jack/status/20") == storage._cache_key(
        "https://x.com/jack/status/20"
    )
    assert storage._cache_key(
        "https://fxtwitter.com/jack/status/20"
    ) == storage._cache_key("https://x.com/jack/status/20")
    assert storage._cache_key("https://phixiv.net/artworks/1") == storage._cache_key(
        "https://pixiv.net/artworks/1"
    )


def test_alternate_links_map_to_platform():
    assert storage.platform_for_url("https://vxtiktok.com/@u/video/1") == "tiktok"
    assert storage.platform_for_url("https://twittpr.com/i/status/20/video/1") == (
        "twitter"
    )
    assert storage.platform_for_url("https://phixiv.net/artworks/1") == "pixiv"


def test_alternate_links_pass_extraction_and_allowlist(m, monkeypatch):
    monkeypatch.setattr(
        m,
        "allowed_domains",
        [
            "x.com",
            "instagram.com",
            "tiktok.com",
            "reddit.com",
            "bsky.app",
            "pixiv.net",
        ],
    )
    for url in (
        "https://fixupx.com/jack/status/20",
        "https://fxtwitter.com/jack/status/20",
        "https://vxtwitter.com/jack/status/20",
        "https://twittpr.com/i/status/20/video/1",
        "https://kkinstagram.com/p/CxYzAbCdEfG/",
        "https://eeinstagram.com/reel/CxYzAbCdEfG/",
        "https://vxtiktok.com/@u/video/1",
        "https://rxddit.com/r/aww/comments/1abc/test/",
        "https://fxbsky.app/profile/bsky.app/post/3kabc",
        "https://phixiv.net/artworks/123456",
    ):
        extracted = m._extract_url(f"look here: {url}")
        assert extracted != url  # rewritten to the real platform
        assert m.is_allowed_domain(extracted) is True


def test_plain_pixiv_link_is_queued_as_images(m, monkeypatch):
    class _Queue:
        def __init__(self):
            self.items = []

        def put(self, item):
            self.items.append(item)

        def qsize(self):
            return len(self.items)

    queue = _Queue()
    monkeypatch.setattr(m, "download_queue", queue)
    monkeypatch.setattr(m, "queued_user_downloads", {})
    monkeypatch.setattr(m, "active_user_downloads", {})
    message = make_message("https://phixiv.net/artworks/123456")

    m.enqueue_download(message, "https://phixiv.net/artworks/123456")

    _prio, _seq, job = queue.items[0]
    assert job["url"] == "https://pixiv.net/artworks/123456"
    assert job["image"] is True


def test_run_job_routes_pixiv_to_gallery_dl(m, monkeypatch, tmp_path):
    image = tmp_path / "1.jpg"
    image.write_bytes(b"x")
    seen = {}

    def fake_fetch_images(url, token=None, cookie_file=None):
        seen["url"] = url
        return [str(image)], "caption"

    def fail_fetch_media(*args, **kwargs):
        raise AssertionError("yt-dlp path must not be used for pixiv")

    class _Gate:
        def acquire(self, small=False):
            return object()

        def release(self, entry):
            pass

    monkeypatch.setattr(m, "gate", _Gate())
    monkeypatch.setattr(m, "_fetch_images", fake_fetch_images)
    monkeypatch.setattr(m, "_fetch_media_files", fail_fetch_media)

    job, _owner = m._start_job("https://pixiv.net/artworks/123456")
    m._run_job(job, "https://phixiv.net/artworks/123456")

    assert seen["url"] == "https://pixiv.net/artworks/123456"
    assert job["data"]["kind"] == "photo"
    assert job["data"]["paths"] == [str(image)]



# ---------------------------------------------------------------------------
# audio-source detection (card wording: "the track will appear here")
# ---------------------------------------------------------------------------

def test_looks_like_audio():
    assert media.looks_like_audio("https://music.yandex.ru/album/1/track/2")
    assert media.looks_like_audio("https://on.soundcloud.com/abc")
    assert media.looks_like_audio("https://artist.bandcamp.com/track/x")
    assert not media.looks_like_audio("https://www.youtube.com/watch?v=x")
    assert not media.looks_like_audio("https://disk.yandex.ru/d/abc")


def test_working_card_is_audio_aware(m, monkeypatch):
    import main

    seen = []
    monkeypatch.setattr(main, "_query_article", lambda key, *a, **k: seen.append(key) or key)

    main._query_working_result("id1", "https://music.yandex.ru/album/1/track/2", "en")
    main._query_working_result("id2", "https://www.youtube.com/watch?v=x", "en")
    main._query_working_result(
        "id3", "https://www.youtube.com/watch?v=x", "en", mode="audio"
    )

    assert seen == ["qr_working_audio", "qr_working", "qr_working_audio"]


# ---------------------------------------------------------------------------
# _route_name
# ---------------------------------------------------------------------------

def test_route_name(m, monkeypatch):
    monkeypatch.setattr(media, "fallback_proxy_url", "socks5h://home:1080")
    monkeypatch.setattr(media, "relay_proxy_urls", ["socks5h://relay:1080"])
    assert media._route_name(None) == "direct"
    assert media._route_name("socks5h://home:1080") == "home"
    assert media._route_name("socks5h://relay:1080") == "relay1"
    assert media._route_name("socks5h://other:1080") == "direct"


# ---------------------------------------------------------------------------
# queue priority
# ---------------------------------------------------------------------------

def test_light_job_priority():
    assert main._is_light_job(audio=True, image=False) is True
    assert main._is_light_job(audio=False, image=True) is True
    assert main._is_light_job(audio=False, image=False) is False


# ---------------------------------------------------------------------------
# _build_ydl_opts (shared by the PM and guest/inline download paths)
# ---------------------------------------------------------------------------

def test_build_ydl_opts_skeleton(m, monkeypatch):
    monkeypatch.setattr(media, "js_runtime", None)
    opts = media._build_ydl_opts(12345, "ba/b", 1000)
    assert opts["format"] == "ba/b"
    assert opts["outtmpl"] == (
        f"{media.config.output_folder}/12345_%(playlist_index|)s.%(ext)s"
    )
    assert opts["max_filesize"] == 1000
    assert opts["socket_timeout"] == 30
    assert "postprocessors" not in opts
    # shared network options (impersonation / PO token provider) are merged in
    for k, v in media._ydl_net_opts().items():
        assert opts[k] == v


def test_build_ydl_opts_audio_postprocessor(m, monkeypatch):
    monkeypatch.setattr(media, "js_runtime", None)
    opts = media._build_ydl_opts(1, "ba/b", 1000, audio=True)
    assert opts["postprocessors"] == [
        {"key": "FFmpegExtractAudio", "preferredcodec": "mp3"},
        {"key": "FFmpegMetadata"},
    ]


def test_build_ydl_opts_js_runtime(m, monkeypatch):
    monkeypatch.setattr(media, "js_runtime", {"deno": {"path": "deno"}})
    opts = media._build_ydl_opts(1, "b", 1000)
    assert opts["js_runtimes"] == {"deno": {"path": "deno"}}
    assert opts["remote_components"] == {"ejs:github"}

    monkeypatch.setattr(media, "js_runtime", None)
    opts = media._build_ydl_opts(1, "b", 1000)
    assert "js_runtimes" not in opts


def test_import_starts_no_background_threads(m):
    """run() is the only place that may start the bot and its threads."""
    import threading

    names = [t.name for t in threading.enumerate()]
    assert "cookie-watchdog" not in names
    assert "stats-report" not in names
    assert callable(m.run)


# ---------------------------------------------------------------------------
# _tg_fetch_file (reads cookie documents from the shared Bot API volume)
# ---------------------------------------------------------------------------

def test_tg_fetch_file_reads_local_path(m, tmp_path):
    doc = tmp_path / "file_15.txt"
    doc.write_bytes(b"cookie-data")
    assert m._tg_fetch_file(str(doc)) == b"cookie-data"


def test_tg_fetch_file_missing_raises_cleanly(m):
    with pytest.raises(RuntimeError):
        m._tg_fetch_file("/nonexistent/dir/file.txt")


# ---------------------------------------------------------------------------
# caption builders (_title_link / _rich_title)
# ---------------------------------------------------------------------------

def test_title_link_shows_post_text_as_quote_and_source_label():
    caption = main._title_link(
        "https://www.threads.com/@u/post/X",
        "работаю водителем <трамвая> 3 месяца",
        "📸",
    )
    assert caption.startswith("<blockquote>")
    assert "&lt;трамвая&gt;" in caption  # post text is escaped
    assert '<a href="https://www.threads.com/@u/post/X">source</a>' in caption
    assert caption.index("</blockquote>") < caption.index("<a href")


def test_title_link_caps_long_text_but_keeps_the_link():
    caption = main._title_link("https://example.com/x", "текст " * 500)
    body = caption.split("</blockquote>")[0].removeprefix("<blockquote>")
    assert len(body) <= main._CAPTION_TEXT_LIMIT
    assert body.endswith("…")
    assert '<a href="https://example.com/x">source</a>' in caption


def test_title_link_without_text_is_just_the_source_link():
    assert main._title_link("https://example.com/x", "") == (
        '<a href="https://example.com/x">source</a>'
    )


def test_rich_title_puts_text_above_the_source_link():
    parts = main._rich_title("https://example.com/x", "hello", "📸")
    assert parts[0] == "hello\n\n"
    assert parts[-1].kwargs == {"text": "source", "url": "https://example.com/x"}


def test_safe_filename_sanitizes_and_falls_back():
    assert main._safe_filename("a/b:c*?") == "a b c"
    assert main._safe_filename("   ... ") == ""
    assert main._safe_filename("", fallback="audio") == "audio"
    assert len(main._safe_filename("x" * 200)) == 60


def test_build_ydl_opts_audio_writes_tags(m):
    opts = media._build_ydl_opts("tok", "ba/b", 1000, audio=True)
    keys = [pp["key"] for pp in opts["postprocessors"]]
    assert "FFmpegExtractAudio" in keys
    assert "FFmpegMetadata" in keys


def test_get_downloaded_file_backfills_info_fields(m, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "max_filesize", 10**9)
    clip = tmp_path / "a.mp3"
    clip.write_bytes(b"x")
    info = {
        "title": "Название",
        "artist": "Артист",
        "duration": 84.4,
        "requested_downloads": [{"filepath": str(clip)}],
    }

    download = main._get_downloaded_file(info)

    assert download["title"] == "Название"
    assert download["artist"] == "Артист"
    assert download["duration"] == 84.4


def test_ig_cookie_probe_error_detection():
    err = Exception(
        "ERROR: [Instagram] X: Video info extraction failed: HTTP Error 400: "
        "Bad Request (caused by <HTTPError 400: Bad Request>)"
    )
    assert media._is_ig_cookie_probe_error(err)
    # logged-in web call answered with a login/challenge page instead of JSON
    html = Exception(
        "ERROR: [Instagram] X: Failed to parse JSON (caused by "
        "JSONDecodeError(\"Expecting value in '<!DOCTYPE ': line 1 column 1 "
        "(char 0)\")); please report this issue on https://github.com/yt-dlp/yt-dlp/issues?q="
    )
    assert media._is_ig_cookie_probe_error(html)
    assert not media._is_ig_cookie_probe_error(Exception("some other error"))
    assert not media._is_ig_cookie_probe_error(
        Exception("Failed to parse JSON (caused by JSONDecodeError('null'))")
    )


def test_ig_app_api_opts_switch_and_restore():
    opts = {"extractor_args": {"youtubepot-bgutilhttp": {"base_url": ["http://pot"]}}}
    media._use_ig_app_api(opts)
    assert opts["extractor_args"]["instagram"]["app_id"] == ["ios"]
    assert opts["extractor_args"]["youtubepot-bgutilhttp"]["base_url"] == ["http://pot"]
    assert opts["http_headers"]["User-Agent"] == media._IG_APP_UA
    media._use_ig_web_api(opts)
    assert "instagram" not in opts["extractor_args"]
    assert opts["extractor_args"]["youtubepot-bgutilhttp"]["base_url"] == ["http://pot"]
    assert "http_headers" not in opts


def test_ig_app_probe_reports_session_and_gate(monkeypatch, tmp_path):
    ck = tmp_path / "ck.txt"
    ck.write_text(
        "# Netscape HTTP Cookie File\n"
        "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t2147483647\tsessionid\tSECRET\n"
    )
    header = media._cookie_header(str(ck))
    assert header == "sessionid=SECRET"
    pk = media._ig_shortcode_to_pk("Dgwl6v2DYkJ")
    assert pk == 4048902829829359881

    class Response:
        status_code = 200

        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    url = "https://www.instagram.com/reel/Dgwl6v2DYkJ/?dmpr=abc"

    monkeypatch.setattr(
        media.requests, "get",
        lambda *a, **k: Response({"message": "We're sorry, but something went wrong."}),
    )
    ok, summary = media._ig_app_probe(url, str(ck))
    assert not ok
    assert "We're sorry" in summary

    monkeypatch.setattr(media.requests, "get", lambda *a, **k: Response({"items": [{}]}))
    ok, summary = media._ig_app_probe(url, str(ck))
    assert ok and summary == "items=1"

    monkeypatch.setattr(
        media.requests, "get",
        lambda *a, **k: Response(
            {
                "title": "This content isn't available to everyone",
                "description": "It can't be seen by certain audiences.",
            }
        ),
    )
    ok, summary = media._ig_app_probe(url, str(ck))
    assert not ok and "certain audiences" in summary


def test_validate_instagram_cookies_accepts_either_client(monkeypatch):
    monkeypatch.setattr(media, "fallback_proxy_url", None)
    monkeypatch.setattr(media, "relay_proxy_urls", [])
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc\n"
    )

    class Response:
        def __init__(self, status, payload, text=""):
            self.status_code = status
            self.payload = payload
            self.text = text
            self.headers = {}

        def json(self):
            return self.payload

    responses = [
        Response(401, {"message": "Please wait"}),
        Response(200, {"user": {"pk": "1"}}),
    ]
    urls = []

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, proxies=None):
        urls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(media.requests, "get", fake_get)
    ok, detail = media.validate_instagram_cookies(data)
    assert ok and detail == "ok"
    assert urls[0] == "https://www.instagram.com/"
    assert urls[1].startswith("https://i.instagram.com/")

    monkeypatch.setattr(
        media.requests, "get",
        lambda *a, **k: Response(
            200, {"message": "We're sorry, but something went wrong."}
        ),
    )
    ok, detail = media.validate_instagram_cookies(data)
    assert not ok
    assert "We're sorry" in detail
    assert "no fb_dtsg" in detail

    ok, detail = media.validate_instagram_cookies(".example.com\tTRUE\t/\tTRUE\t0\tx\ty\n")
    assert not ok and "no instagram cookies" in detail


def test_validate_instagram_cookies_web_start_page_token(monkeypatch):
    monkeypatch.setattr(media, "fallback_proxy_url", None)
    monkeypatch.setattr(media, "relay_proxy_urls", [])
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc\n"
    )
    calls = []

    class Response:
        status_code = 200
        headers = {}
        text = '<script>"DTSGInitialData",[],{"token":"tok"}</script>'

        def json(self):
            return {}

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, proxies=None):
        calls.append((url, headers, allow_redirects))
        return Response()

    monkeypatch.setattr(media.requests, "get", fake_get)
    ok, detail = media.validate_instagram_cookies(data)
    assert ok and detail == "ok"
    assert len(calls) == 1
    url, headers, allow_redirects = calls[0]
    assert url == "https://www.instagram.com/"
    assert allow_redirects is False
    assert headers["Accept"].startswith("text/html")
    assert headers["Sec-Fetch-Dest"] == "document"


def test_validate_instagram_cookies_reports_both_clients(monkeypatch):
    monkeypatch.setattr(media, "fallback_proxy_url", None)
    monkeypatch.setattr(media, "relay_proxy_urls", [])
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tcsrftoken\ttok123\n"
    )

    class Response:
        def __init__(self, status, payload):
            self.status_code = status
            self.payload = payload
            self.headers = {}
            self.text = ""

        def json(self):
            return self.payload

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, proxies=None):
        if "i.instagram.com" in url:
            return Response(
                200, {"message": "We're sorry, but something went wrong."}
            )
        return Response(401, {"message": "Please wait a few minutes."})

    monkeypatch.setattr(media.requests, "get", fake_get)
    ok, detail = media.validate_instagram_cookies(data)
    assert not ok
    assert "web: 401 Please wait" in detail
    assert "app: 200 We're sorry" in detail


def test_validate_instagram_cookies_uses_home_first_with_csrf(monkeypatch):
    monkeypatch.setattr(media, "fallback_proxy_url", "socks5h://home:1080")
    monkeypatch.setattr(media, "relay_proxy_urls", [])
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tcsrftoken\ttok123\n"
    )
    calls = []

    class Response:
        status_code = 200
        headers = {}
        text = '<script>"DTSGInitialData",[],{"token":"tok"}</script>'

        def json(self):
            return {}

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, proxies=None):
        calls.append(
            {
                "url": url,
                "headers": headers,
                "proxies": proxies,
                "allow_redirects": allow_redirects,
            }
        )
        return Response()

    monkeypatch.setattr(media.requests, "get", fake_get)
    ok, detail = media.validate_instagram_cookies(data)
    assert ok and detail == "ok"
    # proxies are preferred over direct; home succeeds on the first request
    assert len(calls) == 1
    proxy = {"http": "socks5h://home:1080", "https": "socks5h://home:1080"}
    assert calls[0]["proxies"] == proxy
    assert calls[0]["url"] == "https://www.instagram.com/"
    assert calls[0]["allow_redirects"] is False
    assert calls[0]["headers"]["X-CSRFToken"] == "tok123"
    assert calls[0]["headers"]["X-Requested-With"] == "XMLHttpRequest"
    assert "sessionid=abc" in calls[0]["headers"]["Cookie"]


def test_validate_instagram_cookies_tries_relay_before_home(monkeypatch):
    monkeypatch.setattr(media, "relay_proxy_urls", ["socks5h://relay:1080"])
    monkeypatch.setattr(media, "fallback_proxy_url", "socks5h://home:1080")
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc\n"
    )
    calls = []

    class Response:
        status_code = 200
        headers = {}
        text = '<script>"DTSGInitialData",[],{"token":"tok"}</script>'

        def json(self):
            return {}

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, proxies=None):
        calls.append((url, proxies))
        return Response()

    monkeypatch.setattr(media.requests, "get", fake_get)
    ok, detail = media.validate_instagram_cookies(data)
    assert ok and detail == "ok"
    # relay is tried before home and direct; it succeeds on the first request
    assert len(calls) == 1
    assert calls[0] == (
        "https://www.instagram.com/",
        {"http": "socks5h://relay:1080", "https": "socks5h://relay:1080"},
    )


def test_validate_instagram_cookies_reports_sessionid_rejected(monkeypatch):
    monkeypatch.setattr(media, "fallback_proxy_url", None)
    monkeypatch.setattr(media, "relay_proxy_urls", [])
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc\n"
    )

    class Response:
        def __init__(self, status, headers=None, payload=None):
            self.status_code = status
            self.headers = headers or {}
            self.payload = payload or {}
            self.text = ""

        def json(self):
            return self.payload

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, proxies=None):
        if "i.instagram.com" in url:
            return Response(
                200, payload={"message": "We're sorry, but something went wrong."}
            )
        return Response(
            302,
            headers={
                "Location": "https://www.instagram.com/",
                "Set-Cookie": "sessionid=deleted; expires=Thu, 01-Jan-1970 00:00:01 GMT",
            },
        )

    monkeypatch.setattr(media.requests, "get", fake_get)
    ok, detail = media.validate_instagram_cookies(data)
    assert not ok
    assert "web: 302 sessionid rejected" in detail
    assert "app: 200 We're sorry" in detail


def test_validate_instagram_cookies_skips_direct_after_proxy_verdict(monkeypatch):
    monkeypatch.setattr(media, "fallback_proxy_url", "socks5h://home:1080")
    monkeypatch.setattr(media, "relay_proxy_urls", [])
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc\n"
    )
    calls = []

    class Response:
        def __init__(self, status, headers=None, payload=None):
            self.status_code = status
            self.headers = headers or {}
            self.payload = payload or {}
            self.text = ""

        def json(self):
            return self.payload

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, proxies=None):
        calls.append((url, proxies))
        if "i.instagram.com" in url:
            return Response(
                200, payload={"message": "We're sorry, but something went wrong."}
            )
        return Response(
            302,
            headers={
                "Location": "https://www.instagram.com/",
                "Set-Cookie": "sessionid=deleted; expires=Thu, 01-Jan-1970 00:00:01 GMT",
            },
        )

    monkeypatch.setattr(media.requests, "get", fake_get)
    ok, detail = media.validate_instagram_cookies(data)
    assert not ok
    assert "via home: web: 302 sessionid rejected" in detail
    assert " | " not in detail  # direct VPS route was not probed
    assert len(calls) == 2
    assert all(proxies for _, proxies in calls)


def test_validate_instagram_cookies_falls_back_to_direct_on_proxy_error(monkeypatch):
    monkeypatch.setattr(media, "fallback_proxy_url", "socks5h://home:1080")
    monkeypatch.setattr(media, "relay_proxy_urls", [])
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc\n"
    )
    calls = []

    class Response:
        status_code = 200
        headers = {}
        text = '<script>"DTSGInitialData",[],{"token":"tok"}</script>'

        def json(self):
            return {}

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, proxies=None):
        calls.append(proxies)
        if proxies:
            raise media.requests.ConnectionError("proxy down")
        return Response()

    monkeypatch.setattr(media.requests, "get", fake_get)
    ok, detail = media.validate_instagram_cookies(data)
    assert ok and detail == "ok"
    assert calls[0] and calls[1] and calls[2] is None


def test_ig_http_get_prefers_curl_cffi_impersonation(monkeypatch):
    calls = []

    class FakeCffiRequests:
        @staticmethod
        def get(url, **kwargs):
            calls.append((url, kwargs))
            return "response"

    monkeypatch.setattr(media, "cffi_requests", FakeCffiRequests)
    monkeypatch.setattr(media, "impersonate_target", "chrome")
    out = media._ig_http_get(
        "https://www.instagram.com/",
        headers={"A": "b", "User-Agent": "custom"},
        allow_redirects=False,
        proxy="socks5h://home:1080",
        impersonate=True,
    )
    assert out == "response"
    url, kwargs = calls[0]
    assert url == "https://www.instagram.com/"
    assert kwargs["impersonate"] == "chrome"
    assert kwargs["headers"] == {"A": "b"}
    assert kwargs["allow_redirects"] is False
    assert kwargs["proxies"] == {
        "http": "socks5h://home:1080",
        "https": "socks5h://home:1080",
    }

    # app/plain probes must keep the caller's User-Agent and skip impersonation
    requests_calls = []

    class FakeRequests:
        @staticmethod
        def get(url, **kwargs):
            requests_calls.append((url, kwargs))
            return "plain"

    monkeypatch.setattr(media, "requests", FakeRequests)
    out = media._ig_http_get(
        "https://i.instagram.com/api/v1/accounts/current_user/",
        headers={"User-Agent": "Instagram app"},
    )
    assert out == "plain"
    assert requests_calls[0][1]["headers"] == {"User-Agent": "Instagram app"}
    assert "impersonate" not in requests_calls[0][1]


def test_fetch_media_files_instagram_starts_without_cookies(m, monkeypatch, tmp_path):
    monkeypatch.setattr(
        media, "_cookie_for", lambda url, tag: pytest.fail("cookies must not be used")
    )
    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "_proxy_chain", lambda: [None])

    calls = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts
            calls.append("cookie" if opts.get("cookiefile") else "nocookie")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            return {"title": "t", "id": "x"}

    monkeypatch.setattr(media.yt_dlp, "YoutubeDL", FakeYDL)

    _, info, _ = media._fetch_media_files("https://www.instagram.com/p/X/")

    assert calls == ["nocookie"]
    assert info and info["id"] == "x"


def test_fetch_media_files_instagram_cookies_are_a_fallback(m, monkeypatch, tmp_path):
    cookie = tmp_path / "ck.txt"
    cookie.write_text("cookies")
    monkeypatch.setattr(media, "_cookie_for", lambda url, tag: str(cookie))
    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "_proxy_chain", lambda: [None])

    calls = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts
            calls.append("cookie" if opts.get("cookiefile") else "nocookie")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            if not self.opts.get("cookiefile"):
                raise Exception(
                    "ERROR: [Instagram] X: You need to log in to access this content."
                )
            return {"title": "t", "id": "x"}

    monkeypatch.setattr(media.yt_dlp, "YoutubeDL", FakeYDL)

    _, info, _ = media._fetch_media_files("https://www.instagram.com/p/X/")

    assert calls == ["nocookie", "cookie"]
    assert info and info["id"] == "x"


def test_fetch_media_files_restricted_post_falls_back_to_cookies(
    m, monkeypatch, tmp_path
):
    """The logged-out 'not available to everyone' ruling must retry with cookies."""
    cookie = tmp_path / "ck.txt"
    cookie.write_text("cookies")
    monkeypatch.setattr(media, "_cookie_for", lambda url, tag: str(cookie))
    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "_proxy_chain", lambda: [None])

    calls = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts
            calls.append("cookie" if opts.get("cookiefile") else "nocookie")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            if not self.opts.get("cookiefile"):
                raise Exception(
                    "ERROR: [Instagram] Deqi9YSoVTl: This content isn't "
                    "available to everyone: It can't be seen by certain audiences."
                )
            return {"title": "t", "id": "x"}

    monkeypatch.setattr(media.yt_dlp, "YoutubeDL", FakeYDL)

    _, info, _ = media._fetch_media_files("https://www.instagram.com/p/X/")

    assert calls == ["nocookie", "cookie"]
    assert info and info["id"] == "x"


def test_fetch_media_files_drops_instagram_cookies_after_400(m, monkeypatch, tmp_path):
    cookie = tmp_path / "ck.txt"
    cookie.write_text("cookies")
    monkeypatch.setattr(media, "_cookie_for", lambda url, tag: str(cookie))
    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "_proxy_chain", lambda: [None])
    monkeypatch.setattr(media, "_ig_app_probe", lambda url, ck: (True, "items=1"))

    calls = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts
            if not opts.get("cookiefile"):
                calls.append("nocookie")
            elif opts.get("extractor_args", {}).get("instagram"):
                calls.append("app")
            else:
                calls.append("cookie")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            if not self.opts.get("cookiefile"):
                if len(calls) == 1:
                    raise Exception("ERROR: [Instagram] X: login required")
                return {"title": "t", "id": "x"}
            raise Exception(
                "ERROR: [Instagram] X: Video info extraction failed: "
                "HTTP Error 400: Bad Request"
            )

    monkeypatch.setattr(media.yt_dlp, "YoutubeDL", FakeYDL)

    _, info, _ = media._fetch_media_files("https://www.instagram.com/p/X/")

    assert calls == ["nocookie", "cookie", "app", "nocookie"]
    assert info and info["id"] == "x"


def test_fetch_media_files_gated_post_drops_rejected_cookies(
    m, monkeypatch, tmp_path
):
    """A gated post answers the logged-in web call with an HTML page.

    App-session cookies make `/media/<id>/info/` return a login page, which
    yt-dlp reports as `Failed to parse JSON ... '<!DOCTYPE ...'`. That is the
    same cookie rejection as the HTTP 400 case: switch to the mobile API
    first (the session's API), then — if that also fails — drop the cookies,
    retry anonymously and surface the audience-gate ruling (mapped to
    `err_restricted`) instead of a generic parse error.
    """
    cookie = tmp_path / "ck.txt"
    cookie.write_text("cookies")
    monkeypatch.setattr(media, "_cookie_for", lambda url, tag: str(cookie))
    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "_proxy_chain", lambda: [None])
    monkeypatch.setattr(media, "_ig_app_probe", lambda url, ck: (True, "items=1"))

    ruling = (
        "ERROR: [Instagram] X: This content isn't available to everyone: "
        "It can't be seen by certain audiences."
    )
    calls = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts
            if not opts.get("cookiefile"):
                calls.append("nocookie")
            elif opts.get("extractor_args", {}).get("instagram"):
                calls.append("app")
            else:
                calls.append("cookie")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            if self.opts.get("cookiefile"):
                raise Exception(
                    "ERROR: [Instagram] X: Failed to parse JSON (caused by "
                    "JSONDecodeError(\"Expecting value in '<!DOCTYPE ': line 1 "
                    "column 1 (char 0)\")); please report this issue on "
                    "https://github.com/yt-dlp/yt-dlp/issues?q="
                )
            raise Exception(ruling)

    monkeypatch.setattr(media.yt_dlp, "YoutubeDL", FakeYDL)

    with pytest.raises(Exception) as caught:
        media._fetch_media_files("https://www.instagram.com/reel/X/")

    assert calls == ["nocookie", "cookie", "app", "nocookie"]
    assert "certain audiences" in str(caught.value)
    message = main._download_error_message(caught.value, lang="en")
    assert message == t("err_restricted", lang="en")


def test_fetch_media_files_gated_post_uses_app_api_cookies(
    m, monkeypatch, tmp_path
):
    """The app API accepts the app-session cookies the web API rejects."""
    cookie = tmp_path / "ck.txt"
    cookie.write_text(
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tsessionid\tFAKE\n"
    )
    monkeypatch.setattr(media, "_cookie_for", lambda url, tag: str(cookie))
    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "_proxy_chain", lambda: [None])
    monkeypatch.setattr(media, "_ig_app_probe", lambda url, ck: (True, "items=1"))

    calls = []

    class FakeYDL:
        last_opts = None

        def __init__(self, opts):
            self.opts = opts
            FakeYDL.last_opts = opts
            if not opts.get("cookiefile"):
                calls.append("nocookie")
            elif opts.get("extractor_args", {}).get("instagram"):
                calls.append("app")
            else:
                calls.append("cookie")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            if not self.opts.get("cookiefile"):
                raise Exception(
                    "ERROR: [Instagram] X: This content isn't available to "
                    "everyone: It can't be seen by certain audiences."
                )
            if not self.opts.get("extractor_args", {}).get("instagram"):
                # yt-dlp clears the sessionid on a login redirect and saves
                # the gutted jar right back into the file it was given
                with open(self.opts["cookiefile"], "w") as f:
                    f.write("# Netscape HTTP Cookie File\n")
                raise Exception(
                    "ERROR: [Instagram] X: Failed to parse JSON (caused by "
                    "JSONDecodeError(\"Expecting value in '<!DOCTYPE ': line 1 "
                    "column 1 (char 0)\"))"
                )
            # the app attempt must see the pristine session, not the gutted file
            assert "sessionid" in open(self.opts["cookiefile"]).read()
            return {"title": "t", "id": "x", "requested_downloads": []}

    monkeypatch.setattr(media.yt_dlp, "YoutubeDL", FakeYDL)

    _, info, _ = media._fetch_media_files("https://www.instagram.com/reel/X/")

    assert calls == ["nocookie", "cookie", "app"]
    assert info and info["id"] == "x"
    # the app attempt carries the mobile UA yt-dlp otherwise does not set
    assert FakeYDL.last_opts["http_headers"]["User-Agent"] == media._IG_APP_UA
    assert FakeYDL.last_opts["extractor_args"]["instagram"]["app_id"] == ["ios"]



def test_guest_hint_uses_bot_username():
    for lang in ("en", "ru"):
        text = t("qr_no_url_text", lang=lang, bot_name="@testbot")
        assert "@testbot" in text
        assert "@botname" not in text
        assert len(text) < 100  # keep the guest hint short


def test_query_article_passes_bot_username(monkeypatch):
    class _User:
        username = "testbot"

    monkeypatch.setattr(main.bot, "user", _User())
    seen = {}

    def fake_t(key, lang=None, **kwargs):
        seen[key] = kwargs
        return "text"

    monkeypatch.setattr(main, "t", fake_t)
    main._query_article("qr_no_url", "en")

    assert seen["qr_no_url_text"]["bot_name"] == "@testbot"


def test_cookie_temp_files_are_unique(monkeypatch, tmp_path):
    import os

    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "platform_for_url", lambda url: "instagram")

    def fake_get_global_cookie_file(platform, dest):
        with open(dest, "w", encoding="utf-8") as f:
            f.write("cookies")
        return True

    monkeypatch.setattr(media, "get_global_cookie_file", fake_get_global_cookie_file)

    first = media._cookie_for("https://www.instagram.com/p/X/", "img")
    second = media._cookie_for("https://www.instagram.com/p/X/", "img")

    assert first and second
    assert first != second
    assert os.path.exists(first) and os.path.exists(second)


def test_fetch_images_retries_with_fresh_cookie(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(main.config, "output_folder", str(tmp_path))
    cookies = []

    def fake_cookie(url, tag):
        path = tmp_path / f"cookie_{tag}_{len(cookies)}.txt"
        path.write_text("cookies", encoding="utf-8")
        cookies.append(path)
        return str(path)

    monkeypatch.setattr(main, "_cookie_for", fake_cookie)
    calls = []

    def fake_run(cmd, capture_output=True, text=True, timeout=600):
        calls.append(cmd)
        if "-j" in cmd:
            import json

            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps([[3, "url", {"description": "Post caption"}]]),
                stderr="",
            )
        downloads = [call for call in calls if "-j" not in call]
        if len(downloads) == 1:
            return SimpleNamespace(
                returncode=1, stdout="", stderr="transient instagram error"
            )
        paths = []
        for index in (1, 2):
            path = tmp_path / f"12345_{index}.jpg"
            path.write_bytes(b"image")
            paths.append(str(path))
        return SimpleNamespace(
            returncode=0, stdout="\n".join(paths + paths) + "\n", stderr=""
        )

    monkeypatch.setattr(main.subprocess, "run", fake_run)

    files, caption = main._fetch_images(
        "https://www.instagram.com/p/X/", token=12345
    )

    assert len(files) == 2
    assert len(calls) == 3  # failed download, retry, metadata/caption
    assert caption == "Post caption"
    assert all(not path.exists() for path in cookies)


def test_fetch_images_instagram_anonymous_first(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(main.config, "output_folder", str(tmp_path))
    cookies = []

    def fake_cookie(url, tag):
        path = tmp_path / f"cookie_{tag}.txt"
        path.write_text("cookies", encoding="utf-8")
        cookies.append(path)
        return str(path)

    monkeypatch.setattr(main, "_cookie_for", fake_cookie)
    calls = []

    def fake_run(cmd, capture_output=True, text=True, timeout=600):
        calls.append(cmd)
        if "-j" in cmd:
            return SimpleNamespace(
                returncode=0,
                stdout='[[3, "url", {"description": "caption"}]]',
                stderr="",
            )
        if "--cookies" not in cmd:
            return SimpleNamespace(returncode=1, stdout="", stderr="login required")
        path = tmp_path / "1.jpg"
        path.write_bytes(b"image")
        return SimpleNamespace(returncode=0, stdout=str(path) + "\n", stderr="")

    monkeypatch.setattr(main.subprocess, "run", fake_run)

    files, caption = main._fetch_images("https://www.instagram.com/p/X/")

    downloads = [call for call in calls if "-j" not in call]
    assert "--cookies" not in downloads[0]  # public posts need no account
    assert "--cookies" in downloads[1]  # burner session only as fallback
    assert len(downloads) == 2
    assert files and caption == "caption"
    assert all(not path.exists() for path in cookies)


def test_source_label_is_plain():
    for url in (
        "https://www.instagram.com/p/X/",
        "https://x.com/u/status/1",
        "https://www.tiktok.com/@u/video/1",
        "https://www.youtube.com/watch?v=x",
        "https://example.com/file.mp4",
    ):
        assert main._source_label(url) == "source"


def test_title_link_uses_source_label_not_domain():
    caption = main._title_link(
        "https://www.instagram.com/p/X/", "Post text", "📸"
    )
    assert ">source</a>" in caption
    assert "instagram.com</a>" not in caption


def test_source_emoji_ids_for_known_services():
    assert main._source_emoji("https://www.instagram.com/p/X/")[0] == (
        "5463238270693416950"
    )
    assert main._source_emoji("https://x.com/u/status/1")[0] == (
        "5465453979896913711"
    )
    # Yandex Music uses the service logo, not the global Yandex "Я" mark
    assert main._source_emoji("https://music.yandex.ru/album/1/track/2")[0] == (
        "5462953286728425091"
    )
    assert main._source_emoji("https://disk.yandex.ru/d/abc")[0] == (
        "5462896876627958549"
    )
    assert main._source_emoji("https://example.com/x") is None


def test_title_link_uses_service_icon():
    caption = main._title_link("https://www.instagram.com/p/X/", "Post", "📸")
    assert '<tg-emoji emoji-id="5463238270693416950">📸</tg-emoji>' in caption
    assert ">source</a>" in caption
    assert caption.count("📸") == 1  # the icon replaces the generic emoji


def test_rich_title_uses_service_icon():
    parts = main._rich_title("https://www.instagram.com/p/X/", "hello", "📸")
    assert parts[0] == "hello\n\n"
    assert parts[1].kwargs["custom_emoji_id"] == "5463238270693416950"
    assert parts[-1].kwargs["text"] == "source"


def test_is_gif_video_detection():
    assert main._is_gif_video(
        {"url": "https://video.twimg.com/tweet_video/abc.mp4"}
    )
    assert not main._is_gif_video(
        {"url": "https://video.twimg.com/ext_tw_video/1/pu/vid/1/abc.mp4"}
    )
    assert not main._is_gif_video({})


def test_gif_command_enqueues_one_off_gif(m, monkeypatch):
    from conftest import make_message

    calls = []
    monkeypatch.setattr(
        m, "enqueue_download", lambda *a, **k: calls.append((a, k))
    )

    m.download_gif_command(make_message("/gif https://x.com/u/status/1"))

    assert len(calls) == 1
    assert calls[0][1]["gif"] is True
