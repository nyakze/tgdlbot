# tgdlbot

A self-hosted Telegram media downloader bot based on
[ssebastianoo/yt-dlp-telegram](https://github.com/ssebastianoo/yt-dlp-telegram)
(MIT). It downloads media from YouTube, TikTok, Instagram, Twitter/X, Threads,
VK Video, Pinterest, Bluesky, Facebook, Twitch, Reddit, Vimeo, Dailymotion,
OK.ru, Rutube, SoundCloud, Streamable, mail.ru, Bandcamp, Mixcloud, Audiomack,
Yandex Music/Disk and anything yt-dlp/gallery-dl supports, and sends it back in
chat.

Original code and ideas belong to the upstream author (MIT); our changes are
described below.

📖 Also available in Russian: [README_ru.md](README_ru.md)

## Features

- **Videos by link** via yt-dlp: YouTube, TikTok, Instagram, Twitter/X, Threads,
  VK Video, Pinterest, Bluesky and hundreds of other sites
- **Images and galleries** via gallery-dl (Pinterest boards etc.): `/image`
- **Embed-fixer links**: paste `fixupx`, `fxtwitter`, `vxtwitter`, `twittpr`,
  `kkinstagram`, `eeinstagram`,
  `vxtiktok`, `rxddit`, `fxbsky` or `phixiv` links — they are rewritten to the
  real post URL and downloaded normally (Pixiv artworks are fetched as images
  automatically)
- **MP3 audio**: `/audio`, manual format picker: `/custom`
- **Access requests**: `/start` from a new user logs their id, username and
  first/last name and sends the admin inline buttons
  "✅ Grant access / ⛔ Ban"
- **Access log** in `data/access.log` — easy to look up who to grant access to
- **Global cookies** (admin): send a `cookies.txt` to the bot, it gets
  validated and automatically applied per platform on downloads
- **Background cookie checks** — expired session → the admin gets an alert
- **Optional local Telegram Bot API support** — use the official API by
  default (50MB upload limit), or connect a local Bot API server for files up
  to 2GB
- **Guest mode**: `@botname <link>` in **any** chat — the bot posts the result
  there without being a member (Bot API 10.0). Replying to a message that
  contains a link with the bot's mention works too
- **Live progress & carousels**: an instant "downloading" card with moon-phase
  progress 🌑→🌕 and route hints ("trying mirror 1..."); the card turns into
  the video itself, photo posts arrive as swipeable **carousels** (Telegram
  rich messages)
- **Optional anti-bot retry chain**: direct → random relay → home connection
  (residential IP over WireGuard) when YouTube bot-checks the datacenter IP
- **Instant repeats**: downloads are cached (canonical link keys) — repeat
  links and photo posts are served immediately
- Download queue, retries, automatic temp file cleanup
- Russian and English UI: Russian by default, English is opt-in via `/lang`

## Quick start (Docker)

1. Create a bot with @BotFather and get its token.

2. Clone the repository and create a config:

   ```sh
   git clone https://github.com/nyakze/tgdlbot && cd tgdlbot
   cp example.config.py config.py
   # fill in at least: token, admin_id, secret_key
   # language: "ru" (default) or "en"; English is opt-in via /lang
   ```

   `config.py`, `.env` and `data/` (database, logs) are gitignored.

3. Create the data directory. The bot runs as non-root UID/GID `1000` by
   default; if your host user differs, set `BOT_UID` and `BOT_GID` in `.env`
   and use matching values below:

   ```sh
   mkdir -p data/tmp
   chown -R 1000:1000 data
   chmod 700 data data/tmp
   ```

   The container uses `./data/tmp` as `/tmp` for downloads and ffmpeg work.

4. Start the stack:

   ```sh
   docker compose up -d --build
   docker compose logs -f bot
   ```

   The first build takes ~10-15 minutes (all dependencies are prebuilt wheels,
   it is mostly downloads).

### Optional: local Bot API server (2GB files)

By default `api_base_url = None` uses the official `api.telegram.org` server,
which has a 50MB upload limit. To send larger files, you can run a local
Telegram Bot API server. The bundled `local-api` compose profile does this for
you using the [aiogram/telegram-bot-api](https://github.com/aiogram/telegram-bot-api)
Docker image:

1. Get your `api_id` and `api_hash` at
   [my.telegram.org](https://my.telegram.org) → API development tools.
2. Add them to `.env` (gitignored):

   ```sh
   cp .env.example .env
   # edit .env:
   TELEGRAM_API_ID=12345678
   TELEGRAM_API_HASH=0123456789abcdef0123456789abcdef
   ```

3. Set these values in `config.py`:

   ```python
   api_base_url = "http://telegram-bot-api:8081"
   max_filesize = 2000000000
   ```

4. Start the stack with the profile enabled:

   ```sh
   docker compose --profile local-api up -d --build
   ```

The profile starts an internal `telegram-bot-api` service on the compose
network (its port is not published). Its data lives in the `bot-api-data`
named volume, which the bot already mounts read-only at `/app/data/bot-api`
with group 101 access — that is what makes `getFile` paths returned in
`--local` mode readable from disk. Rebuild/recreate the bot after changing
`config.py` (`docker compose --profile local-api up -d --force-recreate bot`).
Never commit `.env` or share your `api_id`/`api_hash`.

## Build & updates

- The image is built from source (no registry involved) — all dependencies are
  prebuilt wheels, a build takes ~10-15 minutes.
- To keep yt-dlp / gallery-dl fresh (extractors break often when sites change),
  rebuild monthly, e.g. a cron line:

  ```cron
  0 5 1 * * cd /opt/tgdlbot && docker compose build bot && docker compose up -d
  ```

- `.github/workflows/docker.yml` — CI build check, catches broken builds early.
  `.github/workflows/deploy.yml` — optional one-click deploy template via SSH
  (secrets `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`).

## Access flow

- A new user presses `/start` → a line goes to `data/access.log` and the
  database (status `pending`), and the admin receives a message with buttons.
- Until approved, everything except `/start` is blocked for that user.
- Admin commands: `/allow <id|@user>`, `/deny <id|@user>` (or by replying to a
  message), `/pending`, `/users`.
- Statuses: `pending` → `allowed` / `banned`. The user is notified either way.

Example log line:

```
2026-11-25 12:00:00 | /start | id=123456789 | @vasya_pupkin | Vasya Pupkin | status=pending
```

## Guest mode

With **Guest Mode** (Bot API 10.0) anyone can type `@yourbot <link>` in **any**
chat and the bot posts the result there — without being added to the chat.
**Replying to a message that contains a link** with the bot's mention works too.

What it looks like:

1. An instant "🪄 Downloading..." card with live progress
   (📥 45% 🌔▰▰▰▰▱) and route hints when working around bot-checks
   (🔗 direct → 🪞 mirror N → 🏠 home channel).
2. The finished **video replaces the card** as a rich message with a video
   block (with preview and streaming); photo posts arrive as swipeable
   **carousels** 📸.
3. Repeat links are served instantly from the cache (videos and carousels).

Notes:

- **The allowlist applies here too**: only authorized users get results;
  everyone else receives a "no access" card (the attempt is written to
  `data/access.log` — another way to see who wants access).
- On failure the card turns into a text message with the exact reason.
- Ask for the soundtrack by putting `audio`, `sound`, `song` or `music`
  (also `аудио`, `звук`, `трек`, `песня`, `музыка`) anywhere in the request,
  e.g. `@yourbot audio <link>`. Replying with the keyword to the bot's own
  delivered video works too — the source link is recovered from the caption.
  Audio-only sources are tracks anyway.
- Oversized or slow downloads fall back to a button — finish in private chat.

Setup:

1. In **BotFather** (your bot → Bot Settings): enable **Guest Mode**.
   **Inline Mode** can stay off — with it enabled the client hijacks input
   starting with `@botname` (put any character before the mention for guest
   calls).
2. The public tunnel URL is configured in the host-only `config.py`
   (`tunnel_base_url`); TLS and routing live in your external gateway or
   reverse proxy.
3. `docker compose up -d`. The bot stack runs no TLS listener and publishes no
   ports; point your gateway's public HTTPS route at the bot's internal
   `:8090`.

## Cookies

**Important:** use **throwaway accounts**! Cookies from your main
Google/Instagram account in automated downloads are a straight path to getting
that account banned.

1. Create a separate (throwaway) account on the platform.
2. Log in from a separate browser profile and export cookies with the
   [Get cookies.txt LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY)
   extension.
3. Send the file to the bot — **just as a file** (or with the caption
   `/cookies`, or right after the `/cookies` command; from the admin — global
   cookies for everyone; from a regular user — personal, optional).
4. The bot detects the platforms, saves the cookies and validates the session
   with a test request.

A background watchdog re-checks the cookies periodically (daily by default) and
alerts the admin when they expire. Manual check: `/checkcookies`. Status:
`/cookies`.

Test URLs used for validation are set in `cookie_test_urls` (config.py).

## Commands

| Command | Description |
|---|---|
| `/start` | Request access (new users) / help |
| `/download <link>` | Download video |
| `/nocache <link>` | Re-download, ignoring the delivery cache |
| `/audio <link>` | Download MP3 |
| `/image <link>` | Images/gallery (Pinterest etc.) |
| `/custom <link>` | Choose format manually |
| `/sites` | List of supported sites (sent to DM when used in a group) |
| `/cookies` | Cookies: status, upload, delete |
| `/queue` | Download queue |
| `/lang` | Switch language |
| `/allow`, `/deny`, `/pending`, `/users` | Admin: access management |
| `/checkcookies` | Admin: check cookies now |

You can also just send a link — or **reply with the bot's mention to a message
that contains one**.

## Operations

- Memory: the bot + yt-dlp peak at several hundred MB (a local Bot API server
  adds more). On a 1GB host keep `max_global_concurrent_downloads: 1` and have
  swap/zram.
- Backups: copy `config.py`, `.env` and `data/db.db` if needed; never commit
  them.
- `access.log` rotation: logrotate (weekly, 8 archives) is recommended.
- Optional WireGuard proxy chain: put configs in `data/wg/relay-1.conf`,
  `data/wg/relay-2.conf`, `data/wg/home.conf`, start with
  `docker compose --profile wg up -d`, and uncomment the proxy URLs in
  `config.py` (`relay_proxy_urls` / `fallback_proxy_url`). The configs contain
  private keys and are gitignored.
- yt-dlp updates: rebuild monthly as described in
  [Build & updates](#build--updates).

## Credits

- [ssebastianoo/yt-dlp-telegram](https://github.com/ssebastianoo/yt-dlp-telegram) —
  the base bot this fork builds on (MIT)
- [tskau/cobold](https://github.com/tskau/cobold) — its tunnel-based inline
  downloading (via [cobalt](https://github.com/imputnet/cobalt) tunnels)
  inspired the guest/inline delivery design here (MIT)
- [yt-dlp](https://github.com/yt-dlp/yt-dlp) and
  [gallery-dl](https://github.com/mikf/gallery-dl) — the download engines

## License

MIT — see `LICENSE`.
