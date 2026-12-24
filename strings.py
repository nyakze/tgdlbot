"""User-facing strings for the bot.

Language resolution order: explicit `lang` argument → per-thread language set
from the current user (`set_current_lang`) → `language` in config.py (Russian
by default). English is opt-in via /lang — the Telegram client language is
never used for inference.
"""

import threading

import config

STRINGS: dict[str, dict[str, str]] = {
    "en": {
        # help
        "help_text": (
            "🎬 <b>Download videos by link</b>: YouTube, TikTok, Instagram, "
            "Twitter/X, Threads, VK Video, Pinterest, Bluesky and many more.\n\n"
            "Just send a link.\n\n"
            "<b>Commands</b>\n"
            "/download &lt;link&gt; — download video\n"
            "/nocache &lt;link&gt; — re-download, ignoring the cache\n"
            "/audio &lt;link&gt; — download MP3\n"
            "/gif &lt;link&gt; — download as a .gif file\n"
            "/image &lt;link&gt; — images/gallery (Pinterest etc.)\n"
            "/custom &lt;link&gt; — choose format manually\n"
            "/sites — list of supported sites\n"
            "/cookies — personal cookies (optional)\n"
            "/queue — download queue\n"
            "/lang — switch language"
        ),
        "sites_title": "🌐 <b>Supported sites</b>",
        "sites_images_any": (
            "🖼 <b>Images/galleries:</b> any site gallery-dl supports "
            "(Pinterest boards, etc.)"
        ),
        "sites_images_list": "🖼 <b>Images/galleries:</b> {sites}",
        "sites_footer": "Just send a link — the bot will pick the right mode.",
        "sites_sent_dm": "📬 Sent the list to your DM.",
        "admin_help_text": (
            "\n\n<b>Admin commands</b>\n"
            "/allow &lt;id|@user&gt; — grant access\n"
            "/deny &lt;id|@user&gt; — ban\n"
            "/pending — access requests\n"
            "/users — all users\n"
            "/cookies — global cookies status\n"
            "/checkcookies — check cookies now\n\n"
            "Global cookies: send a <code>cookies.txt</code> with the caption "
            "<code>/cookies</code>."
        ),
        # start / access flow
        "start_welcome_new": (
            "👋 Hi! Your access request has been sent to the admin — "
            "you'll be able to download videos right after it is approved."
        ),
        "start_welcome_again": (
            "⏳ Your request has already been sent — please wait for approval."
        ),
        "start_banned": "⛔ Access denied.",
        "access_request_notify": (
            "🆕 Access request\n\n"
            "ID: <code>{user_id}</code>\n"
            "Username: {username}\n"
            "Name: {name}\n"
            "Time: {time}"
        ),
        "btn_grant": "✅ Grant access",
        "btn_ban": "⛔ Ban",
        "notify_granted": "🎉 Access granted! Send a video link.",
        "notify_banned": "⛔ Access denied.",
        "no_access": "🔒 No access. Press /start to request it.",
        "admin_only": "⛔ Admin only.",
        "cb_admin_only": "This button is for the admin.",
        "cb_no_access": "🔒 No access.",
        "cb_format_unavailable": "Format no longer available",
        "cb_not_yours": "This is not your request",
        "access_usage": (
            "Usage: /allow <code>id|@user</code> (or reply to a message)."
        ),
        "access_granted_reply": "✅ Access granted: {user_id}",
        "access_banned_reply": "⛔ User {user_id} has been banned.",
        "access_granted_edit": "\n\n✅ Access granted ({time})",
        "access_banned_edit": "\n\n⛔ Banned ({time})",
        "pending_none": "No pending requests.",
        "pending_header": "📋 Access requests:\n\n",
        "users_none": "No users yet.",
        "users_header": "👥 Users:\n\n",
        # URL validation
        "invalid_url": "Invalid URL.",
        "invalid_url_image_domain": (
            "Invalid URL. This domain is not allowed for image downloads."
        ),
        "invalid_url_youtube": "Invalid YouTube link.",
        "invalid_url_domains": (
            "Invalid URL. Supported: YouTube, TikTok, Instagram, Twitter/X, "
            "Threads, VK Video, Pinterest, Bluesky and more."
        ),
        # download flow
        "downloading_progress": "📥 Скачиваю {title}\n\n{moon} {bar} {perc}%",
        "not_allowed": "⛔ You are not allowed to use this bot.",
        "too_many_downloads": (
            "Too many concurrent downloads (limit {limit})."
        ),
        "queued_position": "⏳ In queue — position {position} (≈{eta})",
        "downloading": "📥 Downloading...",
        "downloading_images": "📥 Downloading images...",
        "sending_files": "📤 Sending files to Telegram...",
        "sending_file": "📤 Sending file to Telegram...",
        "file_forwarded": "✅ File forwarded",
        "no_media_found": "No media files found to send.",
        "download_cancelled": (
            "Download cancelled — file exceeds the *{limit}MB* limit."
        ),
        "err_too_large": (
            "The file is larger than the {limit}MB limit for guest requests."
        ),
        "unexpected_error": "Unexpected error, please try again later.",
        # download errors
        "err_age_restricted": (
            "This video is age-restricted. Load cookies from a logged-in "
            "account (/cookies) to make it downloadable."
        ),
        "err_members": "This video is available to channel members only.",
        "err_premiere": "This video hasn't been released yet, try again later.",
        "err_private": "This content is private.",
        "err_yt_ratelimit": (
            "YouTube is currently limiting third-party downloaders, "
            "please try again later."
        ),
        "err_restricted": (
            "This post is limited to certain audiences (e.g. by age or "
            "region). Upload browser-exported cookies from an account that "
            "can see it (/cookies) to download it."
        ),
        "err_login": (
            "This content requires login or the site is limiting us. "
            "Please try again later."
        ),
        "err_login_required": (
            "🔒 This content is visible to logged-in users only (or the site "
            "is blocking the bot). Send the link to the admin — the site's "
            "cookies may need updating."
        ),
        "err_no_video": "No video found in this post. For images use /image <link>.",
        "err_text_only_post": (
            "This post has no photo or video to download — it's text-only "
            "or uses an unsupported attachment."
        ),
        "err_threads_quoted_unavailable": (
            "The video is in a quoted post that is unavailable — the original "
            "was deleted, is private, or is not visible to this session."
        ),
        "err_threads_quoted_needs_cookies": (
            "The video is in a quoted post hidden from anonymous requests. "
            "If you can see it in your account, upload Threads cookies via "
            "/cookies (in private chat with the bot) and send the link again."
        ),
        "err_unavailable": (
            "This content is unavailable (removed, region-locked or hidden)."
        ),
        "err_generic": "Failed to download the media, please try again later.",
        # commands
        "usage_download": "Usage: `/download link`",
        "usage_nocache": "Usage: `/nocache link`",
        "usage_audio": "Usage: `/audio link`",
        "usage_gif": "Usage: `/gif link`",
        "usage_image": "Usage: `/image link`",
        "usage_forward": "Usage: `/forward link`",
        "forward_not_allowed": "⛔ You are not allowed to forward videos.",
        "forward_not_configured": "forward_to is not configured.",
        "getting_formats": "Getting formats...",
        "failed_formats": "Failed to fetch formats, please try again later.",
        "choose_format": "Choose a format",
        "queue_status": (
            "🔄 Active: {active} · waiting: {waiting} · slots: {slots}"
        ),
        "eta_s": "{n} s",
        "eta_m": "{n} min",
        "eta_h": "{n} h",
        "stats_title": "📊 Statistics — {period}",
        "stats_totals": "Requests: {total} (✅ {ok} · ❌ {err} · ⚡ cache {cache})",
        "stats_users": "Unique users: 24h {d1} · 7d {d7} · 30d {d30} · all {all}",
        "stats_traffic": "Transferred: {size} · average download: {avg}",
        "stats_domains": "🌐 Top services:",
        "stats_routes": "🚀 Routes:",
        "stats_top_users": "👥 Top users by requests:",
        "stats_top_bytes": "💾 Top users by traffic:",
        "stats_errors": "⚠️ Frequent errors:",
        "stats_none": "no data",
        "stats_auto_title": "🗓 Scheduled stats report — {period}",
        "stats_modes": "🧭 By interaction type:",
        "stats_days": "📅 Activity by day:",
        "stats_user_unknown": "Unknown user {name} — check /users",
        "settings_report_hint": (
            "⚙️ Automatic stats report to the admin DM.\n"
            "Choose the interval:"
        ),
        "settings_off": "Off",
        "settings_1d": "Daily",
        "settings_7d": "Weekly",
        "settings_30d": "Monthly",
        "settings_saved": "Saved: {period}",
        "quality_hint": (
            "🎬 Video quality: {current}p\n"
            "Set: {choices}"
        ),
        "quality_saved": "🎬 Quality set to {value}",
        "yamusic_code": "🎵 Open {url} and enter the code: {code}\nWaiting for confirmation...",
        "yamusic_ok": "✅ Yandex Music linked — tracks will download now.",
        "yamusic_fail": "❌ Yandex authorization failed: {error}",
        "yamusic_expired": "⌛ The code expired — run /yamusic again.",
        "yamusic_forgot": (
            "🗑 Yandex Music token deleted and revoked.\n"
            "It won't show up in id.yandex.ru → Apps (that list is for "
            "third-party services only). To clean up the record itself: "
            "id.yandex.ru → Security → Devices → remove «Yandex Music Player»."
        ),
        "yamusic_track_only": (
            "🎵 This Yandex Music link is not a track, an album or a playlist — "
            "artist pages aren't supported yet."
        ),
        "yamusic_album_pm_only": (
            "🎵 Yandex Music albums can only be downloaded in a private chat "
            "with the bot — send the link to me directly."
        ),
        "yamusic_album_progress": "🎵 Album: downloading track {i} of {n}…",
        "yamusic_album_truncated": (
            "🎵 The album has more tracks than the bot sends per request — "
            "only the first {limit} were delivered."
        ),
        "yamusic_playlist_pm_only": (
            "🎵 Yandex Music playlists can only be downloaded in a private chat "
            "with the bot — send the link to me directly."
        ),
        "yamusic_playlist_progress": "🎵 Playlist: downloading track {i} of {n}…",
        "yamusic_playlist_truncated": (
            "🎵 The playlist has more tracks than the bot sends per request — "
            "only the first {limit} were delivered."
        ),
        "vk_audio_needs_cookies": (
            "🎵 VK audio needs a logged-in VK session — ask the bot admin to "
            "upload VK browser cookies via /cookies (export while logged in "
            "at vk.ru)."
        ),
        "vk_audio_playlist_pm_only": (
            "🎵 VK audio playlists can only be downloaded in a private chat "
            "with the bot — send the link to me directly."
        ),
        "vk_audio_progress": "🎵 VK playlist: downloading track {i} of {n}…",
        "vk_audio_truncated": (
            "🎵 The playlist has more tracks than the bot sends per request — "
            "only the first {limit} were delivered."
        ),
        "vk_audio_verification": (
            "❌ VK asked for verification/captcha for this session — upload "
            "fresh VK cookies via /cookies."
        ),
        "stats_alltime": (
            "🗓 All time: {total} requests · {users} users · {size} · 🔄 {trans} transcoded"
        ),
        "stats_transcodes": "🔄 Transcoded for compatibility: {n}",
        # cookies
        "cookies_global_header": "🍪 Global cookies:\n{list}\n\n"
        "Check now: /checkcookies\n"
        "Delete a stale set: /cookies del &lt;platform&gt; [account_id]\n"
        "Update: send the <code>cookies.txt</code> file as the next message "
        "(replaces the least recently updated set).\n"
        "Keep a second account and rotate: send <code>/cookies add</code> "
        "first, then the file.",
        "cookies_global_entry": "  {platform} — updated {updated_at}",
        "cookies_global_entry_sets": "  {platform} — {count} sets ({slots}), last updated {updated_at}",
        "cookies_mode_add": "➕ Mode: ADD — the next file becomes an extra account (rotation).",
        "cookies_mode_replace": "♻️ Mode: replace — the next file refreshes the least recently updated set.",
        "cookies_global_empty": (
            "🍪 No global cookies loaded.\n\n"
            "<b>How to load:</b>\n"
            "1. Export cookies with the "
            '<a href="https://github.com/kairi003/Get-cookies.txt-LOCALLY?tab=readme-ov-file#from-webstore">Get cookies.txt LOCALLY</a> '
            "extension (from a separate browser profile with a throwaway "
            "account!).\n"
            "2. Send the <code>cookies.txt</code> here — no caption needed "
            "(send it right after <code>/cookies</code>)."
        ),
        "cookies_personal_present": "🍪 Your personal cookies are saved.",
        "cookies_personal_empty": (
            "No personal cookies saved (optional — global cookies are already "
            "configured by the admin).\n\n"
            "<b>How to load personal cookies:</b>\n"
            "1. Export cookies with the "
            '<a href="https://github.com/kairi003/Get-cookies.txt-LOCALLY?tab=readme-ov-file#from-webstore">Get cookies.txt LOCALLY</a> '
            "extension.\n"
            "2. Send the <code>cookies.txt</code> here — no caption needed "
            "(send it right after <code>/cookies</code>)."
        ),
        "cookie_file_too_large": "File is too large. The limit for cookies.txt is {size}.",
        "cookie_file_empty": "The file is empty.",
        "cookie_bad_encoding": "Invalid encoding — a UTF-8 text file is required.",
        "file_info_error": "Failed to get file information.",
        "toast_granted": "Access granted",
        "toast_banned": "Banned",
        "toast_cookies_deleted": "Cookies deleted",
        "cookies_no_platforms": (
            "No cookies for supported platforms found in the file "
            "({platforms})."
        ),
        "cookies_global_updated": "🍪 Global cookies updated:\n{results}",
        "cookie_line_ok": "  ✅ {platform} — saved, validation passed",
        "cookie_line_noauth": (
            "  ⚠️ {platform} — saved, but NO login cookies found! Export the "
            "cookies while logged in to your account."
        ),
        "cookie_line_fail": (
            "  ⚠️ {platform} — saved, but validation failed: {detail}"
        ),
        "cookie_line_skipped": (
            "  💾 {platform} — saved (session not validated: no test URL)"
        ),
        "cookies_del_usage": (
            "🗑 Delete global cookies:\n"
            "<code>/cookies del instagram</code> — all sets\n"
            "<code>/cookies del instagram 123456</code> — one account "
            "(id from the listing)\n\nSaved platforms: {platforms}"
        ),
        "cookies_del_done": (
            "🗑 Deleted {count} set(s) for {platform}. Sets left: {left}."
        ),
        "cookies_del_none": "Nothing to delete for {platform}.",
        "cookie_action_added": " — extra account added ({n} in pool)",
        "cookie_action_refreshed": " — refreshed ({n} in pool)",
        "cookie_action_replaced": " — replaced the oldest set ({n} in pool)",
        "cookies_saved_personal": "🍪 Personal cookies saved!",
        "cookies_deleted": "🍪 Personal cookies deleted.",
        "cookie_hint": (
            "📎 To upload cookies, just send the <code>cookies.txt</code> file. "
            "It also works with the caption <code>/cookies</code> or right "
            "after the <code>/cookies</code> command."
        ),
        "cookies_checking": "Checking cookies...",
        "cookies_not_loaded": "🍪 No global cookies loaded.",
        "cookies_check_results": "🍪 Check results:\n{results}",
        "cookie_result_line": "  {icon} {platform} — {detail}",
        "cookie_check_ok": "OK",
        "cookie_skip_no_test_url": "no test URL configured, check skipped",
        "cookie_skip_not_loaded": "cookies not loaded",
        "btn_delete": "🗑 Delete",
        # cookie watchdog (admin)
        "cookie_watchdog_fail": (
            "🍪 Cookies for <b>{platform}</b> failed the check — they seem to "
            "have expired.\nSend a new <code>cookies.txt</code>.\n\n"
            "<code>{detail}</code>"
        ),
        "cookie_expiry_suspect": (
            "🍪 Cookies for <b>{platform}</b> seem to be expired — downloads "
            "from this platform are failing.\n"
            "Update them: send a new <code>cookies.txt</code> with the caption "
            "<code>/cookies</code>."
        ),
        # bot command list
        "cmd_start": "Request access and show help",
        "cmd_help": "Show help",
        "cmd_sites": "List of supported sites",
        "cmd_download": "Download a video: /download <link>",
        "cmd_nocache": "Re-download ignoring cache: /nocache <link>",
        "cmd_audio": "Download MP3: /audio <link>",
        "cmd_gif": "Download as GIF file: /gif <link>",
        "cmd_image": "Images/gallery: /image <link>",
        "cmd_custom": "Choose a format: /custom <link>",
        "cmd_cookies": "Cookies: view and upload",
        "cmd_queue": "Download queue",
        "cmd_lang": "Switch language",
        "lang_choose": "🌐 Choose your language / Выберите язык",
        "lang_saved": "✅ Language saved.",
        # guest / inline query results
        "qr_no_access_title": "🔒 No access",
        "qr_no_access_text": (
            "Open the bot in a private chat and press /start to request access."
        ),
        # working-card mode switch (also satisfies Telegram's keyboard
        # requirement for chosen_inline_result.inline_message_id)
        "btn_mode_auto": "🎬 Auto",
        "btn_mode_audio": "🎵 Audio",
        "cb_mode_set_video": "🎬 Video mode",
        "cb_mode_set_audio": "🎵 Audio mode — extracting the sound",
        "cb_mode_expired": "⏳ This request has expired — send the link again",
        "cb_mode_denied": "🙅 Only the person who sent the link can switch the mode",
        "qr_no_url_title": "⬇️ Send a link",
        "qr_no_url_text": (
            "usage: {bot_name} <link>\n"
            "       .{bot_name} <link>"
        ),
        "qr_failed_title": "❌ Download failed",
        "qr_failed_text": "This link could not be downloaded.",
        "qr_big_title": "⏳ Too large for this chat",
        "qr_big_text": (
            "Press the button — the video will be delivered in the bot's "
            "private chat."
        ),
        "qr_dl_title": "✨ {title}",
        "qr_working_title": "🪄 Downloading...",
        "qr_working_text": "⏳ The result will appear here as soon as it is ready ✨",
        "qr_working_audio_title": "🪄 Downloading the track...",
        "qr_working_audio_text": "⏳ The track will appear here as soon as it is ready ✨",
        "qr_result_auto_title": "🪄 Auto — video or photos",
        "qr_result_audio_title": "🎵 Audio only",
        "btn_inline_stub": "ℹ️ Placeholder button — Telegram requires one",
        "cb_inline_stub": (
            "This button does nothing: Telegram only sends inline message ids "
            "for results that carry a keyboard. Pick a card to download."
        ),
        "qr_photo_caption": "📸 {title}\n\n{n} photo(s)",
        "qr_photo_count": "{n} photo(s)",
        "route_direct": "🔗 Trying direct connection...",
        "route_mirror": "🔄 Trying route {n}...",
        "route_home": "🔄 Trying a backup route...",
        "stage_fetching": "🔍 Opening the link...",
        "stage_player": "⚙️ Preparing the player...",
        "stage_token": "🔑 Generating the access token...",
        "stage_challenges": "🧩 Passing the bot check...",
        "stage_publishing": "📤 Publishing the file...",
        "stage_working": "⏳ Still working",
        "stage_pulse": "{spin} {stage} · {elapsed}",
        "stage_merging": "🎞 Merging video & audio...",
        "stage_uploading": "📤 Uploading to Telegram...",
        "stage_converting": "🔄 Converting for compatibility...",
        "cookie_stage_download": "⏳ Receiving cookie file...",
        "cookie_stage_check": "🔍 Checking cookies...",
        "cookie_stage_validate": "🌐 Validating the {platform} session — this can take a minute...",
        "btn_open_bot": "Open bot",
    },
    "ru": {
        # help
        "help_text": (
            "🎬 <b>Скачиваю видео по ссылке</b>: YouTube, TikTok, Instagram, "
            "Twitter/X, Threads, VK Видео, Pinterest, Bluesky и другие сайты.\n\n"
            "Просто пришлите ссылку сообщением.\n\n"
            "<b>Команды</b>\n"
            "/download &lt;ссылка&gt; — скачать видео\n"
            "/nocache &lt;ссылка&gt; — перекачать, игнорируя кеш\n"
            "/audio &lt;ссылка&gt; — скачать MP3\n"
            "/gif &lt;ссылка&gt; — скачать как GIF-файл\n"
            "/image &lt;ссылка&gt; — картинки/галерея (Pinterest и др.)\n"
            "/custom &lt;ссылка&gt; — выбрать формат вручную\n"
            "/sites — список поддерживаемых сайтов\n"
            "/cookies — личные куки (опционально)\n"
            "/queue — очередь загрузок\n"
            "/lang — сменить язык"
        ),
        "sites_title": "🌐 <b>Поддерживаемые сайты</b>",
        "sites_images_any": (
            "🖼 <b>Картинки/галереи:</b> любые сайты, которые поддерживает "
            "gallery-dl (доски Pinterest и т.п.)"
        ),
        "sites_images_list": "🖼 <b>Картинки/галереи:</b> {sites}",
        "sites_footer": "Просто пришлите ссылку — бот сам выберет нужный режим.",
        "sites_sent_dm": "📬 Отправил список вам в личку.",
        "admin_help_text": (
            "\n\n<b>Команды админа</b>\n"
            "/allow &lt;id|@user&gt; — выдать доступ\n"
            "/deny &lt;id|@user&gt; — забанить\n"
            "/pending — заявки на доступ\n"
            "/users — все пользователи\n"
            "/cookies — статус глобальных кук\n"
            "/checkcookies — проверить куки сейчас\n\n"
            "Глобальные куки: пришлите <code>cookies.txt</code> с подписью "
            "<code>/cookies</code>."
        ),
        # start / access flow
        "start_welcome_new": (
            "👋 Привет! Заявка на доступ отправлена администратору — "
            "как одобрит, сразу сможете скачивать видео."
        ),
        "start_welcome_again": (
            "⏳ Заявка уже отправлена и напоминание тоже — ожидайте одобрения."
        ),
        "start_banned": "⛔ Доступ запрещён.",
        "access_request_notify": (
            "🆕 Заявка на доступ\n\n"
            "ID: <code>{user_id}</code>\n"
            "Username: {username}\n"
            "Имя: {name}\n"
            "Время: {time}"
        ),
        "btn_grant": "✅ Выдать доступ",
        "btn_ban": "⛔ Забанить",
        "notify_granted": "🎉 Доступ выдан! Кидайте ссылку на видео.",
        "notify_banned": "⛔ Доступ запрещён.",
        "no_access": "🔒 Нет доступа. Нажмите /start, чтобы запросить его.",
        "admin_only": "⛔ Команда только для админа.",
        "cb_admin_only": "Кнопка только для админа.",
        "cb_no_access": "🔒 Нет доступа.",
        "cb_format_unavailable": "Формат больше недоступен",
        "cb_not_yours": "Это не ваш запрос",
        "access_usage": (
            "Использование: /allow <code>id|@user</code> "
            "(или ответом на сообщение)."
        ),
        "access_granted_reply": "✅ Доступ выдан: {user_id}",
        "access_banned_reply": "⛔ Пользователь {user_id} забанен.",
        "access_granted_edit": "\n\n✅ Доступ выдан ({time})",
        "access_banned_edit": "\n\n⛔ Забанен ({time})",
        "pending_none": "Заявок нет.",
        "pending_header": "📋 Заявки на доступ:\n\n",
        "users_none": "Пользователей ещё нет.",
        "users_header": "👥 Пользователи:\n\n",
        # URL validation
        "invalid_url": "Некорректный URL.",
        "invalid_url_image_domain": (
            "Некорректный URL. Этот домен не поддерживается для загрузки "
            "изображений."
        ),
        "invalid_url_youtube": "Некорректная ссылка YouTube.",
        "invalid_url_domains": (
            "Некорректный URL. Поддерживаются YouTube, TikTok, Instagram, "
            "Twitter/X, Threads, VK Видео, Pinterest, Bluesky и другие сайты."
        ),
        # download flow
        "downloading_progress": "📥 Скачиваю {title}\n\n{moon} {bar} {perc}%",
        "not_allowed": "⛔ Нет доступа к этому боту.",
        "too_many_downloads": (
            "Слишком много одновременных загрузок (лимит {limit})."
        ),
        "queued_position": "⏳ В очереди — позиция {position} (≈{eta})",
        "downloading": "📥 Скачиваю...",
        "downloading_images": "📥 Скачиваю картинки...",
        "sending_files": "📤 Отправляю файлы в Telegram...",
        "sending_file": "📤 Отправляю файл в Telegram...",
        "file_forwarded": "✅ Файл переслан",
        "no_media_found": "Не нашёл медиафайлов для отправки.",
        "download_cancelled": (
            "Загрузка отменена — файл превышает лимит *{limit}MB*."
        ),
        "err_too_large": (
            "Файл больше лимита в {limit}MB для запросов в чате."
        ),
        "unexpected_error": "Непредвиденная ошибка, попробуйте позже.",
        # download errors
        "err_age_restricted": (
            "Видео с возрастным ограничением. Загрузите куки залогиненного "
            "аккаунта (/cookies) — тогда получится скачать."
        ),
        "err_members": "Видео доступно только участникам канала.",
        "err_premiere": "Видео ещё не вышло — попробуйте позже.",
        "err_private": "Этот контент приватный.",
        "err_yt_ratelimit": (
            "YouTube сейчас ограничивает сторонние загрузчики — "
            "попробуйте позже."
        ),
        "err_restricted": (
            "Этот пост ограничен для некоторых аудиторий (например, по "
            "возрасту или региону). Скачать его можно с куками браузерной "
            "сессии аккаунта, которому он виден — загрузить через /cookies."
        ),
        "err_login": (
            "Контент требует входа в аккаунт или сайт нас ограничивает. "
            "Попробуйте позже."
        ),
        "err_login_required": (
            "🔒 Контент виден только залогиненным пользователям (или сайт "
            "блокирует бота). Отправьте ссылку админу — возможно, нужно "
            "обновить куки сайта."
        ),
        "err_no_video": (
            "В посте нет видео. Для картинок используйте /image <ссылка>."
        ),
        "err_text_only_post": (
            "В этом посте нет фото или видео — это текст или "
            "неподдерживаемое вложение."
        ),
        "err_threads_quoted_unavailable": (
            "Видео находится в цитируемом посте, который сейчас недоступен — "
            "оригинал удалён, скрыт или не виден этой сессии."
        ),
        "err_threads_quoted_needs_cookies": (
            "Видео находится в цитируемом посте, скрытом от анонимных "
            "запросов. Если оно видно вам в аккаунте — загрузите Threads "
            "cookies через /cookies в личке с ботом и отправьте ссылку снова."
        ),
        "err_unavailable": (
            "Контент недоступен (удалён, ограничен по региону или скрыт)."
        ),
        "err_generic": "Не удалось скачать медиа, попробуйте позже.",
        # commands
        "usage_download": "Использование: `/download ссылка`",
        "usage_nocache": "Использование: `/nocache ссылка`",
        "usage_audio": "Использование: `/audio ссылка`",
        "usage_gif": "Использование: `/gif ссылка`",
        "usage_image": "Использование: `/image ссылка`",
        "usage_forward": "Использование: `/forward ссылка`",
        "forward_not_allowed": "⛔ Нет прав на пересылку видео.",
        "forward_not_configured": "forward_to не настроен.",
        "getting_formats": "Получаю список форматов...",
        "failed_formats": "Не удалось получить форматы, попробуйте позже.",
        "choose_format": "Выберите формат",
        "queue_status": (
            "🔄 Активно: {active} · в очереди: {waiting} · слотов: {slots}"
        ),
        "eta_s": "{n} с",
        "eta_m": "{n} мин",
        "eta_h": "{n} ч",
        "stats_title": "📊 Статистика — {period}",
        "stats_totals": "Запросов: {total} (✅ {ok} · ❌ {err} · ⚡ кеш {cache})",
        "stats_users": "Уникальных пользователей: 24ч {d1} · 7д {d7} · 30д {d30} · всего {all}",
        "stats_traffic": "Передано: {size} · средняя загрузка: {avg}",
        "stats_domains": "🌐 Топ сервисов:",
        "stats_routes": "🚀 Шлюзы:",
        "stats_top_users": "👥 Топ пользователей по запросам:",
        "stats_top_bytes": "💾 Топ пользователей по трафику:",
        "stats_errors": "⚠️ Частые ошибки:",
        "stats_none": "нет данных",
        "stats_auto_title": "🗓 Автоматический отчёт по статистике — {period}",
        "stats_modes": "🧭 По типам взаимодействия:",
        "stats_days": "📅 Активность по дням:",
        "stats_user_unknown": "Неизвестный пользователь {name} — сверьтесь с /users",
        "settings_report_hint": (
            "⚙️ Автоматический отчёт по статистике в ЛС админа.\n"
            "Выберите интервал:"
        ),
        "settings_off": "Выкл",
        "settings_1d": "Ежедневно",
        "settings_7d": "Еженедельно",
        "settings_30d": "Ежемесячно",
        "settings_saved": "Сохранено: {period}",
        "quality_hint": (
            "🎬 Качество видео: {current}p\n"
            "Выбрать: {choices}"
        ),
        "quality_saved": "🎬 Качество: {value}",
        "yamusic_code": "🎵 Открой {url} и введи код: {code}\nЖду подтверждения...",
        "yamusic_ok": "✅ Яндекс.Музыка привязана — треки будут скачиваться.",
        "yamusic_fail": "❌ Авторизация Яндекса не удалась: {error}",
        "yamusic_expired": "⌛ Код истёк — набери /yamusic ещё раз.",
        "yamusic_forgot": (
            "🗑 Токен Яндекс.Музыки удалён и отозван.\n"
            "В списке «Приложения» на id.yandex.ru он не показывается — там "
            "только сторонние сервисы. Убрать запись целиком: id.yandex.ru → "
            "Безопасность → Входы и устройства → удалить «Yandex Music Player»."
        ),
        "yamusic_track_only": (
            "🎵 Эта ссылка Яндекс.Музыки — не трек, не альбом и не плейлист: "
            "страницы артистов пока не поддерживаются."
        ),
        "yamusic_album_pm_only": (
            "🎵 Альбомы Яндекс.Музыки скачиваются только в личке с ботом — "
            "пришли ссылку мне напрямую."
        ),
        "yamusic_album_progress": "🎵 Альбом: качаю трек {i} из {n}…",
        "yamusic_album_truncated": (
            "🎵 В альбоме больше треков, чем бот отправляет за раз — "
            "доставлены только первые {limit}."
        ),
        "yamusic_playlist_pm_only": (
            "🎵 Плейлисты Яндекс.Музыки скачиваются только в личке с ботом — "
            "пришли ссылку мне напрямую."
        ),
        "yamusic_playlist_progress": "🎵 Плейлист: качаю трек {i} из {n}…",
        "yamusic_playlist_truncated": (
            "🎵 В плейлисте больше треков, чем бот отправляет за раз — "
            "доставлены только первые {limit}."
        ),
        "vk_audio_needs_cookies": (
            "🎵 Для музыки VK нужна авторизованная сессия — попросите админа "
            "бота загрузить куки VK из браузера через /cookies (экспорт со "
            "страницы входа vk.ru)."
        ),
        "vk_audio_playlist_pm_only": (
            "🎵 Плейлисты VK скачиваются только в личке с ботом — пришли "
            "ссылку мне напрямую."
        ),
        "vk_audio_progress": "🎵 Плейлист VK: качаю трек {i} из {n}…",
        "vk_audio_truncated": (
            "🎵 В плейлисте больше треков, чем бот отправляет за раз — "
            "доставлены только первые {limit}."
        ),
        "vk_audio_verification": (
            "❌ VK запросил проверку/капчу для этой сессии — загрузите свежие "
            "куки VK через /cookies."
        ),
        "stats_alltime": (
            "🗓 За всё время: {total} запросов · {users} пользователей · {size} · 🔄 {trans} транскодировано"
        ),
        "stats_transcodes": "🔄 Транскодировано для совместимости: {n}",
        # cookies
        "cookies_global_header": "🍪 Глобальные куки:\n{list}\n\n"
        "Проверить сейчас: /checkcookies\n"
        "Удалить старый набор: /cookies del &lt;platform&gt; [account_id]\n"
        "Обновить: пришлите файл <code>cookies.txt</code> следующим сообщением "
        "(заменит самый старый по дате набор).\n"
        "Держать второй аккаунт и чередовать: сначала <code>/cookies add</code>, "
        "затем файл.",
        "cookies_global_entry": "  {platform} — обновлены {updated_at}",
        "cookies_global_entry_sets": "  {platform} — наборов: {count} ({slots}), обновлён {updated_at}",
        "cookies_mode_add": "➕ Режим: ДОБАВИТЬ — следующий файл станет вторым аккаунтом (чередование).",
        "cookies_mode_replace": "♻️ Режим: заменить — следующий файл обновит самый старый по дате набор.",
        "cookies_global_empty": (
            "🍪 Глобальные куки не загружены.\n\n"
            "<b>Как загрузить:</b>\n"
            "1. Экспортируйте куки расширением "
            '<a href="https://github.com/kairi003/Get-cookies.txt-LOCALLY?tab=readme-ov-file#from-webstore">Get cookies.txt LOCALLY</a> '
            "(из отдельного браузерного профиля с бросовым аккаунтом!).\n"
            "2. Пришлите <code>cookies.txt</code> сюда — подпись не нужна "
            "(файл сразу после <code>/cookies</code> подхватится сам)."
        ),
        "cookies_personal_present": "🍪 Ваши личные куки сохранены.",
        "cookies_personal_empty": (
            "Личные куки не сохранены (не обязательно — общие куки уже "
            "настроены админом).\n\n"
            "<b>Как загрузить личные куки:</b>\n"
            "1. Экспортируйте куки расширением "
            '<a href="https://github.com/kairi003/Get-cookies.txt-LOCALLY?tab=readme-ov-file#from-webstore">Get cookies.txt LOCALLY</a>.\n'
            "2. Пришлите <code>cookies.txt</code> сюда — подпись не нужна "
            "(файл сразу после <code>/cookies</code> подхватится сам)."
        ),
        "cookie_file_too_large": "Файл слишком большой. Лимит для cookies.txt — {size}.",
        "cookie_file_empty": "Файл пустой.",
        "cookie_bad_encoding": "Неверная кодировка — нужен UTF-8 текстовый файл.",
        "file_info_error": "Не удалось получить информацию о файле.",
        "toast_granted": "Доступ выдан",
        "toast_banned": "Забанен",
        "toast_cookies_deleted": "Куки удалены",
        "cookies_no_platforms": (
            "В файле нет кук поддерживаемых платформ ({platforms})."
        ),
        "cookies_global_updated": "🍪 Глобальные куки обновлены:\n{results}",
        "cookie_line_ok": "  ✅ {platform} — сохранены, проверка пройдена",
        "cookie_line_noauth": (
            "  ⚠️ {platform} — сохранены, но кук логина НЕТ! Экспортируйте куки, "
            "будучи залогиненным в аккаунт."
        ),
        "cookie_line_fail": (
            "  ⚠️ {platform} — сохранены, но проверка не пройдена: {detail}"
        ),
        "cookie_line_skipped": (
            "  💾 {platform} — сохранены (сессия не проверена: нет тестовой ссылки)"
        ),
        "cookies_del_usage": (
            "🗑 Удаление глобальных кук:\n"
            "<code>/cookies del instagram</code> — все наборы\n"
            "<code>/cookies del instagram 123456</code> — один аккаунт "
            "(id из списка)\n\nПлатформы с куками: {platforms}"
        ),
        "cookies_del_done": (
            "🗑 Удалено наборов ({platform}): {count}. Осталось: {left}."
        ),
        "cookies_del_none": "У {platform} нет сохранённых наборов для удаления.",
        "cookie_action_added": " — добавлен доп. аккаунт (в пуле: {n})",
        "cookie_action_refreshed": " — обновлён (в пуле: {n})",
        "cookie_action_replaced": " — заменён самый старый набор (в пуле: {n})",
        "cookies_saved_personal": "🍪 Личные куки сохранены!",
        "cookies_deleted": "🍪 Личные куки удалены.",
        "cookie_hint": (
            "📎 Чтобы загрузить куки, просто пришлите файл "
            "<code>cookies.txt</code>. Также работает с подписью "
            "<code>/cookies</code> или сразу после команды <code>/cookies</code>."
        ),
        "cookies_checking": "Проверяю куки...",
        "cookies_not_loaded": "🍪 Глобальные куки не загружены.",
        "cookies_check_results": "🍪 Результаты проверки:\n{results}",
        "cookie_result_line": "  {icon} {platform} — {detail}",
        "cookie_check_ok": "OK",
        "cookie_skip_no_test_url": "тестовый URL не настроен, проверка пропущена",
        "cookie_skip_not_loaded": "куки не загружены",
        "btn_delete": "🗑 Удалить",
        # cookie watchdog (admin)
        "cookie_watchdog_fail": (
            "🍪 Куки <b>{platform}</b> не прошли проверку — похоже, "
            "протухли.\nПришли новый <code>cookies.txt</code>.\n\n"
            "<code>{detail}</code>"
        ),
        "cookie_expiry_suspect": (
            "🍪 Похоже, куки <b>{platform}</b> протухли — загрузки с этой "
            "платформы падают.\n"
            "Обнови: пришли сюда новый <code>cookies.txt</code> с подписью "
            "<code>/cookies</code>."
        ),
        # bot command list
        "cmd_start": "Запрос доступа и справка",
        "cmd_help": "Справка",
        "cmd_sites": "Список поддерживаемых сайтов",
        "cmd_download": "Скачать видео: /download <ссылка>",
        "cmd_nocache": "Перекачать без кеша: /nocache <ссылка>",
        "cmd_audio": "Скачать MP3: /audio <ссылка>",
        "cmd_gif": "Скачать GIF-файлом: /gif <ссылка>",
        "cmd_image": "Картинки/галерея: /image <ссылка>",
        "cmd_custom": "Выбрать формат: /custom <ссылка>",
        "cmd_cookies": "Куки: просмотр и загрузка",
        "cmd_queue": "Очередь загрузок",
        "cmd_lang": "Сменить язык",
        "lang_choose": "🌐 Choose your language / Выберите язык",
        "lang_saved": "✅ Язык сохранён.",
        # guest / inline query results
        "qr_no_access_title": "🔒 Нет доступа",
        "qr_no_access_text": (
            "Откройте бота в личке и нажмите /start, чтобы запросить доступ."
        ),
        # переключатель режима на карточке (и требование Telegram для
        # chosen_inline_result.inline_message_id)
        "btn_mode_auto": "🎬 Авто",
        "btn_mode_audio": "🎵 Аудио",
        "cb_mode_set_video": "🎬 Режим видео",
        "cb_mode_set_audio": "🎵 Режим аудио — извлекаю звук",
        "cb_mode_expired": "⏳ Запрос устарел — пришлите ссылку ещё раз",
        "cb_mode_denied": "🙅 Переключить режим может только тот, кто прислал ссылку",
        "qr_no_url_title": "⬇️ Пришлите ссылку",
        "qr_no_url_text": (
            "как: {bot_name} <ссылка>\n"
            "     .{bot_name} <ссылка>"
        ),
        "qr_failed_title": "❌ Не удалось скачать",
        "qr_failed_text": "Эту ссылку не удалось скачать.",
        "qr_big_title": "⏳ Слишком большое для чата",
        "qr_big_text": (
            "Нажмите кнопку — видео придёт в личку к боту."
        ),
        "qr_dl_title": "✨ {title}",
        "qr_working_title": "🪄 Скачиваю...",
        "qr_working_text": "⏳ Результат появится здесь, как только будет готов ✨",
        "qr_working_audio_title": "🪄 Скачиваю трек...",
        "qr_working_audio_text": "⏳ Трек появится здесь, как только будет готов ✨",
        "qr_result_auto_title": "🪄 Авто — видео или фото",
        "qr_result_audio_title": "🎵 Только звук",
        "btn_inline_stub": "ℹ️ Кнопка-заглушка — так требует Telegram",
        "cb_inline_stub": (
            "Кнопка ничего не делает: Telegram присылает inline message id "
            "только для результатов с клавиатурой. Выберите карточку, чтобы скачать."
        ),
        "qr_photo_caption": "📸 {title}\n\n{n} фото",
        "qr_photo_count": "{n} фото",
        "route_direct": "🔗 Пробую напрямую...",
        "route_mirror": "🔄 Пробую маршрут {n}...",
        "route_home": "🔄 Пробую запасной маршрут...",
        "stage_fetching": "🔍 Открываю ссылку...",
        "stage_player": "⚙️ Готовлю плеер...",
        "stage_token": "🔑 Генерирую токен доступа...",
        "stage_challenges": "🧩 Прохожу проверку бота...",
        "stage_publishing": "📤 Публикую файл...",
        "stage_working": "⏳ Всё ещё работаю",
        "stage_pulse": "{spin} {stage} · {elapsed}",
        "stage_merging": "🎞 Склеиваю видео и аудио...",
        "stage_uploading": "📤 Загружаю в Telegram...",
        "stage_converting": "🔄 Конвертирую для совместимости...",
        "cookie_stage_download": "⏳ Получаю файл с куками...",
        "cookie_stage_check": "🔍 Проверяю куки...",
        "cookie_stage_validate": "🌐 Проверяю сессию {platform} — это может занять минуту...",
        "btn_open_bot": "Открыть бота",
    },
}

_default_lang = getattr(config, "language", "ru")
if _default_lang not in STRINGS:
    _default_lang = "ru"

_thread_local = threading.local()


def default_lang() -> str:
    return _default_lang


def set_current_lang(lang: str | None) -> None:
    """Set the language for the current thread (one handler execution)."""
    _thread_local.lang = lang if lang in STRINGS else _default_lang


def t(key: str, lang: str | None = None, **kwargs) -> str:
    """Return the localized string for `key`, formatted with kwargs.

    Language resolution: explicit `lang` → thread-local (current user) →
    default from config.
    """
    if lang is None:
        lang = getattr(_thread_local, "lang", None) or _default_lang
    if lang not in STRINGS:
        lang = _default_lang
    template = STRINGS[lang].get(key) or STRINGS["en"].get(key, key)
    return template.format(**kwargs) if kwargs else template
