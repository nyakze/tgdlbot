"""Instagram share-sheet links (`/share/<token>`) resolve to the real post.

yt-dlp has no extractor for them: the short link 302s to `/p|reel/<code>/`
only for mobile clients — a desktop UA gets an error page, and yt-dlp's
generic extractor reports the redirect target (site root or a recaptcha
page) as "Unsupported URL". `_ig_share_url` does the redirect itself with a
phone UA and leaves the URL untouched on any failure."""

import media


class _Resp:
    def __init__(self, url, status_code=200):
        self.url = url
        self.status_code = status_code

    def close(self):
        pass


SHARE = "https://www.instagram.com/share/BAVCbDepxd"


def test_share_link_resolves_to_reel(monkeypatch):
    calls = []

    def fake_head(url, **kwargs):
        calls.append((url, kwargs))
        return _Resp("https://www.instagram.com/reel/DgVJ0QERzs0/?hvrq=tracking")

    monkeypatch.setattr(media.requests, "head", fake_head)

    assert (
        media._ig_share_url(SHARE)
        == "https://www.instagram.com/reel/DgVJ0QERzs0/"
    )
    assert calls and calls[0][0] == SHARE
    assert "iPhone" in calls[0][1]["headers"]["User-Agent"]


def test_non_share_urls_never_hit_the_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network must not be used")

    monkeypatch.setattr(media.requests, "head", boom)
    for url in (
        "https://www.instagram.com/reel/DgVJ0QERzs0/",
        "https://www.instagram.com/p/DgSqTuztOB4/",
        "https://example.com/share/BAVCbDepxd",
        "",
    ):
        assert media._ig_share_url(url) == url


def test_head_rejection_falls_back_to_get(monkeypatch):
    monkeypatch.setattr(
        media.requests,
        "head",
        lambda url, **kw: _Resp(url, status_code=405),
    )
    monkeypatch.setattr(
        media.requests,
        "get",
        lambda url, **kw: _Resp("https://www.instagram.com/p/DgSqTuztOB4/"),
    )

    assert (
        media._ig_share_url(SHARE)
        == "https://www.instagram.com/p/DgSqTuztOB4/"
    )


def test_failed_resolution_keeps_original(monkeypatch):
    def boom(*a, **k):
        raise OSError("network down")

    monkeypatch.setattr(media.requests, "head", boom)

    assert media._ig_share_url(SHARE) == SHARE


def test_non_media_redirect_keeps_original(monkeypatch):
    monkeypatch.setattr(
        media.requests,
        "head",
        lambda url, **kw: _Resp("https://www.instagram.com/"),
    )

    assert media._ig_share_url(SHARE) == SHARE


def test_shared_story_is_rewritten_after_resolution(monkeypatch):
    story = (
        "https://www.instagram.com/stories/someone/4040477889587896440/"
        "?utm_source=ig_story_item_share"
    )
    monkeypatch.setattr(
        media.requests, "head", lambda url, **kw: _Resp(story)
    )

    assert media._ig_story_url(media._ig_share_url(SHARE)) == (
        "https://www.instagram.com/p/DgSqTuztOB4/"
    )


def test_fetch_media_files_extracts_the_resolved_url(m, monkeypatch, tmp_path):
    monkeypatch.setattr(media, "_cookie_for", lambda url, tag: None)
    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "_proxy_chain", lambda: [None])
    monkeypatch.setattr(
        media.requests,
        "head",
        lambda url, **kw: _Resp("https://www.instagram.com/reel/DgVJ0QERzs0/"),
    )

    extracted = []

    class FakeYDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            extracted.append(url)
            return {"title": "t", "id": "x"}

    monkeypatch.setattr(media.yt_dlp, "YoutubeDL", FakeYDL)

    media._fetch_media_files(SHARE)

    assert extracted == ["https://www.instagram.com/reel/DgVJ0QERzs0/"]


def test_fetch_images_sends_the_resolved_url_to_gallery_dl(m, monkeypatch, tmp_path):
    monkeypatch.setattr(m.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(m, "_cookie_for", lambda url, tag: None)
    monkeypatch.setattr(
        media.requests,
        "head",
        lambda url, **kw: _Resp("https://www.instagram.com/p/DgSqTuztOB4/"),
    )

    commands = []

    class _Result:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(
        m.subprocess, "run", lambda cmd, **kw: commands.append(cmd) or _Result()
    )

    m._fetch_images(SHARE)

    assert commands and commands[0][-1] == "https://www.instagram.com/p/DgSqTuztOB4/"
