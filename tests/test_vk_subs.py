"""yt-dlp VK extractor workaround for subtitle entries with title=None."""

import yt_dlp.extractor.vk as vk

import media


def test_sanitize_vk_subtitles_fills_missing_title():
    payload = {
        "payload": [
            0,
            {
                "player": {
                    "params": [
                        {
                            "subs": [
                                {"lang": "fr", "title": None},
                                {"lang": "ru", "title": "sub.ru.vtt"},
                                {"lang": "en"},
                            ]
                        }
                    ]
                }
            },
        ]
    }

    media._sanitize_vk_subtitles(payload)

    subs = payload["payload"][1]["player"]["params"][0]["subs"]
    assert subs[0]["title"] == ".srt"
    assert subs[1]["title"] == "sub.ru.vtt"
    assert subs[2]["title"] == ".srt"


def test_vk_parse_json_patch_normalizes_null_subtitle_titles():
    ie = object.__new__(vk.VKBaseIE)
    parsed = ie._parse_json(
        '{"player": {"params": [{"subs": [{"lang": "fr", "title": null}]}]}}',
        "video",
    )

    assert parsed["player"]["params"][0]["subs"][0]["title"] == ".srt"


def test_vk_patch_is_idempotent():
    before = vk.VKBaseIE._parse_json

    media._patch_yt_dlp_vk_subs()

    assert vk.VKBaseIE._parse_json is before
