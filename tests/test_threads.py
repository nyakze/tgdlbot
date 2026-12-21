"""Threads support comes from the `yt-dlp-threads` plugin (upstream yt-dlp
still has no Threads extractor — site-request #7523). Skipped unless the
plugin is installed, so the core test run needs no extra dependency."""

import pytest
import yt_dlp

pytest.importorskip("yt_dlp_plugins.extractor.threads")


def test_threads_extractor_is_registered():
    # creating a YoutubeDL instance loads the installed plugin extractors
    with yt_dlp.YoutubeDL({"quiet": True}):
        pass
    names = [ie.IE_NAME for ie in yt_dlp.extractor.gen_extractor_classes()]
    assert "threads" in names


def test_threads_url_forms_match():
    from yt_dlp_plugins.extractor.threads import ThreadsIE

    for url in (
        "https://www.threads.com/@user/post/DgScNGgD31M",
        "https://www.threads.com/t/DgScNGgD31M",
        "https://www.threads.com/share/_z8W4p5eV",
        "https://www.threads.net/@zuck/post/C8Xw3vLxabc",
    ):
        assert ThreadsIE.suitable(url), url


def test_threads_post_media_keeps_carousel_order_and_caption():
    import media

    html = (
        '<script type="application/json">'
        '{"data": {"posts": ['
        '{"code": "DgU0JQfiKFI", "caption": {"text": "Португалия, вчера вечером"},'
        ' "carousel_media": ['
        ' {"image_versions2": {"candidates": ['
        '   {"url": "https://cdn/a_small.jpg?x=1", "width": 320, "height": 568},'
        '   {"url": "https://cdn/a_big.jpg?x=1", "width": 1080, "height": 1920}]}},'
        ' {"image_versions2": {"candidates": ['
        '   {"url": "https://cdn/b.jpg", "width": 1080, "height": 1920}]}}]},'
        '{"code": "OTHER", "image_versions2": {"candidates": ['
        '   {"url": "https://cdn/other.jpg", "width": 9999, "height": 9999}]}}'
        ']}}'
        "</script>"
    )

    items, caption = media._threads_post_media(html, "DgU0JQfiKFI")

    assert [i["kind"] for i in items] == ["photo", "photo"]
    assert [i["url"] for i in items] == ["https://cdn/a_big.jpg?x=1", "https://cdn/b.jpg"]
    assert caption == "Португалия, вчера вечером"


def test_threads_post_media_mixes_photos_and_videos():
    import media

    html = (
        '<script type="application/json">'
        '{"post": {"code": "MIXED1", "caption": {"text": "mix"}, "carousel_media": ['
        ' {"image_versions2": {"candidates": ['
        '   {"url": "https://cdn/p1.jpg", "width": 1080, "height": 1080}]}},'
        ' {"image_versions2": {"candidates": ['
        '   {"url": "https://cdn/v_thumb.jpg", "width": 640, "height": 360}]},'
        '  "video_versions": ['
        '   {"url": "https://cdn/v_360.mp4", "width": 640, "height": 360},'
        '   {"url": "https://cdn/v_720.mp4", "width": 1280, "height": 720}]},'
        ' {"image_versions2": {"candidates": ['
        '   {"url": "https://cdn/p2.jpg", "width": 1080, "height": 1080}]}}'
        "]}}"
        "</script>"
    )

    items, caption = media._threads_post_media(html, "MIXED1")

    assert [i["kind"] for i in items] == ["photo", "video", "photo"]
    assert items[1]["url"] == "https://cdn/v_720.mp4"  # best rendition
    assert caption == "mix"


def test_carousel_sort_is_numeric():
    import main

    files = ["/x/123_10.jpg", "/x/123_2.jpg", "/x/123_1.jpg"]
    files.sort(key=main._image_number_key)
    assert [f.rsplit("_", 1)[-1] for f in files] == ["1.jpg", "2.jpg", "10.jpg"]


def test_carousel_without_videos_triggers_the_photo_fallback():
    import media

    err = Exception(
        'ERROR: [threads] Post "DgU0JQfiKFI" has no downloadable video '
        "(a carousel with no videos; images are not supported)"
    )
    assert media._is_no_video_error(err)


def test_text_only_post_is_not_treated_as_photo_post():
    import media

    err = Exception(
        'ERROR: [threads] Post "DhKyvW-iBYA" has no downloadable video '
        "(text-only or unsupported)"
    )
    assert media._is_no_video_error(err)
    assert media._is_text_only_post_error(err)

    image_err = Exception(
        'ERROR: [threads] Post "DgU0JQfiKFI" has no downloadable video '
        "(an image post)"
    )
    assert media._is_no_video_error(image_err)
    assert not media._is_text_only_post_error(image_err)


def test_text_only_post_maps_to_clear_message():
    import main
    from strings import t

    detail = (
        'ERROR: [threads] Post "DhKyvW-iBYA" has no downloadable video '
        "(text-only or unsupported)"
    )
    assert (
        main._download_error_message(detail, lang="en")
        == t("err_text_only_post", lang="en")
    )
    assert (
        main._download_error_message(detail, lang="ru")
        == t("err_text_only_post", lang="ru")
    )


def test_threads_post_media_follows_quoted_attachment():
    import media

    html = (
        '<script type="application/json">'
        '{"post": {"code": "OUTER", "media_type": 19,'
        ' "image_versions2": {"candidates": []},'
        ' "caption": {"text": "outer text"},'
        ' "text_post_app_info": {"share_info": {"quoted_attachment_post": {'
        '   "code": "SRC", "media_type": 1,'
        '   "image_versions2": {"candidates": ['
        '     {"url": "https://cdn/quoted.jpg", "width": 1080, "height": 1080}]}'
        " }}}}}"
        "</script>"
    )

    items, caption = media._threads_post_media(html, "OUTER")

    assert [i["url"] for i in items] == ["https://cdn/quoted.jpg"]
    assert caption == "outer text"


def test_unavailable_quoted_post_is_detected():
    import media

    html = (
        '<script type="application/json">'
        '{"post": {"code": "DhKyvW-iBYA", "media_type": 19,'
        ' "image_versions2": {"candidates": []},'
        ' "caption": {"text": "Ну вот, дожились!"},'
        ' "text_post_app_info": {"share_info": {'
        '   "quoted_attachment_post": null,'
        '   "quoted_attachment_post_unavailable": true}}}}'
        "</script>"
    )
    assert media._threads_quote_unavailable(html, "DhKyvW-iBYA")

    available = html.replace(
        '"quoted_attachment_post_unavailable": true',
        '"quoted_attachment_post_unavailable": false',
    )
    assert not media._threads_quote_unavailable(available, "DhKyvW-iBYA")

    plain = (
        '<script type="application/json">'
        '{"post": {"code": "PLAIN", "media_type": 19,'
        ' "image_versions2": {"candidates": []},'
        ' "text_post_app_info": {"share_info": {'
        '   "quoted_attachment_post_unavailable": false}}}}'
        "</script>"
    )
    assert not media._threads_quote_unavailable(plain, "PLAIN")


def test_graphql_fallback_reads_login_only_quoted_video(monkeypatch, tmp_path):
    import json
    import media

    payload = {
        "data": {
            "media": {
                "code": "OUTER",
                "media_type": 19,
                "image_versions2": {"candidates": []},
                "caption": {"text": "outer"},
                "text_post_app_info": {
                    "share_info": {
                        "quoted_attachment_post_unavailable": False,
                        "quoted_attachment_post": {
                            "code": "SRC",
                            "media_type": 2,
                            "image_versions2": {"candidates": []},
                            "video_versions": [
                                {"url": "https://cdn/v.mp4", "width": 612, "height": 612}
                            ],
                        },
                    }
                },
            }
        }
    }
    shell = (
        '{"post_id":"123","RelayAPIConfigDefaults":{"customHeaders":'
        '{"X-IG-App-ID":"1412234116260832"}}}'
        '<script>["LSD",[],{"token":"tok"},323]</script>'
    )

    class FakeResp:
        def __init__(self, url, text):
            self.url = url
            self.text = text

        def raise_for_status(self):
            pass

        def json(self):
            return payload

    posted = {}

    class FakeSession:
        def __init__(self):
            self.headers = {}
            self.cookies = type(
                "C", (), {"set": lambda self, *a, **k: None}
            )()

        def get(self, url, timeout=30, allow_redirects=True):
            return FakeResp(
                "https://www.threads.com/@u/post/OUTER", shell
            )

        def post(self, url, data=None, headers=None, timeout=30):
            posted["url"] = url
            posted["data"] = data
            posted["headers"] = headers
            return FakeResp(url, "{}")

    monkeypatch.setattr(media.requests, "Session", FakeSession)
    ck = tmp_path / "threads_cookies.txt"
    ck.write_text(
        "# Netscape HTTP Cookie File\n"
        ".threads.com\tTRUE\t/\tTRUE\t2147483647\tsessionid\tFAKE\n"
    )
    items, caption = media._fetch_threads_graphql_media(
        "https://www.threads.com/share/x", str(ck)
    )

    assert items == [{"kind": "video", "url": "https://cdn/v.mp4"}]
    assert caption == "outer"
    assert posted["url"] == "https://www.threads.com/api/graphql/"
    assert posted["data"]["doc_id"] == media._THREADS_TARGET_DOC_ID
    variables = json.loads(posted["data"]["variables"])
    assert variables["postID"] == "123"


def test_quoted_unavailable_maps_to_clear_message():
    import main
    from strings import t

    detail = "threads-quoted-post-unavailable"
    assert (
        main._download_error_message(detail, lang="en")
        == t("err_threads_quoted_unavailable", lang="en")
    )
    assert (
        main._download_error_message(detail, lang="ru")
        == t("err_threads_quoted_unavailable", lang="ru")
    )
    detail = "threads-quoted-post-needs-cookies"
    assert (
        main._download_error_message(detail, lang="en")
        == t("err_threads_quoted_needs_cookies", lang="en")
    )
    assert (
        main._download_error_message(detail, lang="ru")
        == t("err_threads_quoted_needs_cookies", lang="ru")
    )


def test_threads_video_caption_uses_full_post_text():
    import media

    full = (
        "Вчера португальская стримерша Beatrizngr с 8 тысячами подписчиков "
        "на твиче решила показать, как выглядит её день."
    )
    info = {
        "title": "Вчера португальская стримерша Beatrizngr с 8 тысячами подписчиков на тви",
        "description": full,
        "requested_downloads": [{"filepath": "/tmp/x.mp4"}],
    }

    media._promote_post_caption(info)

    assert info["title"] == full
    assert info["requested_downloads"][0]["title"] == full


def test_promote_post_caption_keeps_title_when_no_description():
    import media

    info = {"title": "short"}
    media._promote_post_caption(info)
    assert info["title"] == "short"
