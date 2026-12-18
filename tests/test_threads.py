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
