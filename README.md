# Infinity Stickers

A Telegram Sticker Studio for building mixed-format sticker packs.

Turn images, GIFs and videos into Telegram stickers and add them directly to your own sticker packs. Send a file and the bot handles conversion, pack creation and upload. No interaction with the official @Stickers bot is required.

## Features

- Opens a branded Infinity Stickers main menu with pack, tools and help navigation.\n- Creates and manages packs through inline buttons or commands.\n- Automatically creates your first pack and adds subsequent files to the active pack.
- Accepts photos, image documents, GIF, APNG, animated WebP, video and existing Telegram stickers, including TGS.
- Preserves transparency in PNG documents, animated images and supported video inputs.
- Mixes static, animated and video stickers in one pack.
- Lets you switch packs with buttons, create packs and rename their display titles.
- Creates another pack when the current one fills up.
- Accepts albums and multiple files sent in a row.
- Keeps a persistent processing queue and remembers each user's active pack.
- Deletes temporary media and removes completed job records immediately.
- Includes a Linux systemd service with a bounded RAM workspace and automatic restart.

## Quick start

Requires **Python 3.11+**, **FFmpeg** and **FFprobe** with the `libvpx-vp9` encoder. Linux and macOS are supported.

Install FFmpeg using your package manager:

```sh
# Debian / Ubuntu
sudo apt-get update
sudo apt-get install ffmpeg python3-venv

# macOS
brew install ffmpeg
```

Create a bot with [@BotFather](https://t.me/BotFather), then set up the project:

```sh
git clone https://github.com/anmoldeep182012-ai/Infinity-stickers-tg.git
cd Infinity-stickers-tg
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
```

Edit `.env` and set `TELEGRAM_BOT_TOKEN` to your own token, then run:

```sh
.venv/bin/python bot.py
```

Open your bot in Telegram, press **Start** and send an image, GIF or video. Your first pack is published with its first sticker. The bot replies with the sticker and a button to open the pack.

## Using the bot

| Command | Action |
| --- | --- |
| `/start` or `/menu` | Open the main menu. |
| `/packs` | Choose the pack for your next files. |
| `/new My memes` | Create and select another pack; it is published with its first sticker. |
| `/rename New name` | Rename the active pack's display title. Its link stays the same. |
| `/current` | Show the active pack and its link. |
| `/help` | Show usage instructions. |

You can also tap **Rename pack** and reply with the new name. Ownership is checked before pack selection or renaming.

**For the best image quality, send images as files/documents.** Telegram compresses images sent as photos before the bot receives them. Transparent PNG documents retain their alpha channel. The bot preserves aspect ratio and existing transparency; it does not remove backgrounds.

GIFs and videos longer than three seconds use the first three seconds, without audio. To select another segment, add `start=5` to the caption. Include an emoji in the caption to associate it with the sticker; the default is 🙂.

Each file uses the pack selected when it was received. Switching packs affects future files. If a pack is full, its pending files move to the newly created pack automatically.

## Configuration

Settings can be supplied through `.env` or environment variables. Existing environment variables take precedence.

| Variable | Purpose | Default |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Bot token from BotFather. | Required |
| `ALLOWED_USER_ID` | Restrict access to one Telegram user ID. | Empty: each user gets separate packs. |
| `STICKER_TMP_DIR` | Workspace for downloads and conversions. | `data/tmp` |

The bot works in private chats and uses long polling: no domain, webhook or inbound port is needed. Run only one instance per token. Remove any existing webhook before starting this bot.

## Conversion and Telegram limits

| Input | Output |
| --- | --- |
| Static images | WebP with the longest side at 512 px. Uses lossless encoding first, then high-quality compression if needed to fit 512 KB. |
| GIF, APNG, animated WebP | VP9/WebM with composed frames and transparency. |
| Video | VP9/WebM, longest side 512 px, up to 30 FPS, three seconds, no audio and at most 256 KB. |
| Existing compliant WebM sticker | Original bytes are preserved when no trimming is requested. |
| TGS | Original file is preserved after initial size, dimensions and duration checks. Telegram performs final validation. |

Video encoding starts with a high-quality constant-quality pass. Files that exceed the limit use two-pass bitrate adjustment. Output dimensions, duration, codec, audio absence and size are checked locally.

The public Telegram Bot API can download files up to **20 MB**. Larger files are rejected with an explanation. This bot can edit packs it created; forward stickers from other packs to create your own copy. Regular stickers do not require Telegram Premium.

## Run persistently on Linux

The included systemd unit expects the project at `/telegram-bots/stickers-tg`. Install Python 3.11+ and FFmpeg first. The system Python used below must satisfy that version requirement.

```sh
sudo mkdir -p /telegram-bots
sudo git clone https://github.com/anmoldeep182012-ai/Infinity-stickers-tg.git /telegram-bots/stickers-tg
sudo useradd --system --user-group --home-dir /telegram-bots/stickers-tg --shell /usr/sbin/nologin stickers-tg
sudo chown -R stickers-tg:stickers-tg /telegram-bots/stickers-tg
sudo -u stickers-tg python3 -m venv /telegram-bots/stickers-tg/.venv
sudo -u stickers-tg /telegram-bots/stickers-tg/.venv/bin/pip install --no-cache-dir -r /telegram-bots/stickers-tg/requirements.txt
sudo -u stickers-tg cp /telegram-bots/stickers-tg/.env.example /telegram-bots/stickers-tg/.env
sudo chmod 600 /telegram-bots/stickers-tg/.env
sudo -u stickers-tg mkdir -p /telegram-bots/stickers-tg/data /telegram-bots/stickers-tg/logs
```

Set your token in `/telegram-bots/stickers-tg/.env`, then install the service:

```sh
sudo install -m 644 /telegram-bots/stickers-tg/deploy/stickers-tg.service /etc/systemd/system/stickers-tg.service
sudo systemctl daemon-reload
sudo systemctl enable --now stickers-tg.service
sudo systemctl status stickers-tg.service
```

Maintenance commands:

```sh
sudo systemctl restart stickers-tg.service
sudo systemctl stop stickers-tg.service
sudo systemctl disable --now stickers-tg.service
sudo journalctl -u stickers-tg.service -n 30
sudo tail -n 30 /telegram-bots/stickers-tg/logs/bot.log
```

The service starts at boot, restarts after exits and runs as the dedicated `stickers-tg` user. Its conversion workspace is a private **192 MB tmpfs** at `/run/stickers-tg/media`, destroyed on stop or restart. The process has a 512 MB memory limit and swap disabled through systemd; these limits require cgroup support. Large or complex inputs may exceed the resource limits.

## Deploy on Railway

This repository includes a Dockerfile. In Railway, create a service from this GitHub repository and add the variable `TELEGRAM_BOT_TOKEN` from BotFather. Do not commit the token to Git.

**Important: attach a Railway Volume at `/app/data`.** The SQLite database, pack ownership and pending processing queue are stored there. Without a persistent volume, this data can be lost when the container is replaced. The conversion workspace is kept under `/tmp` and is intentionally temporary.

The service uses long polling, so it does not need a public domain or inbound port. Run only one replica for a bot token. If you previously configured a webhook for the token, remove it before starting this service.

## Optional macOS login service

```sh
.venv/bin/python service.py install
.venv/bin/python service.py status
.venv/bin/python service.py restart
.venv/bin/python service.py stop
```

The LaunchAgent starts at login and restarts the process after exits. The Mac must remain awake and connected to the Internet. `stop` unloads the agent for the current session; to remove automatic startup, also remove `~/Library/LaunchAgents/local.stickers-tg.plist`. Do not run macOS and Linux instances with the same token.

## Storage and privacy

- `data/bot.sqlite3` stores pack names, ownership, active selections, the polling offset and pending jobs.
- Pending jobs contain Telegram file references and captions for recovery after a restart. They do not persist downloaded media.
- Downloaded files, decoded frames and encoding artifacts are removed when each conversion finishes. Stale conversion directories are cleaned on startup; the systemd RAM workspace also disappears when the service stops.
- Completed and failed jobs are deleted immediately after processing. No finished-media library is retained.
- Pack contents live on Telegram. Back up `.env` and `data/bot.sqlite3` with the service stopped when migrating hosts.
- Operational logs rotate at approximately 512 KB total. Request URLs, bot tokens and media contents are not logged.
- Credentials, databases, logs, local service backups and temporary files are excluded from Git.

Retries reuse the uploaded sticker's file ID for Telegram deduplication. Interrupted pack creation recovers using its previously persisted name. Temporary network errors and rate limits are retried while the bot continues accepting files.

With the default manual configuration, temporary files briefly use disk under `data/tmp`. Use the supplied Linux service for a RAM-backed workspace.

## Tests

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

Tests exercise real image and FFmpeg conversions, dimensions, duration, file size, audio removal and transparency. They also cover queue persistence, duplicate updates, user isolation, pack selection, creation recovery, full-pack rollover, PNG documents, renaming and completed-job cleanup. They do not contact Telegram or require a token. GitHub Actions runs the tests on Linux.

An optional live smoke test uses a user who has already started the bot. It uploads a transparent image and animation, creates a temporary mixed-format pack, renames it, checks deduplication and deletes the test pack:

```sh
.venv/bin/python scripts/check_live.py
```

This command uses the configured token and makes real Telegram API calls. Its temporary media uses the system temporary directory; set `TMPDIR` to a RAM-backed directory if desired.

## Project layout

```text
bot.py                     Chat commands, callbacks and processing worker
media.py                   Image, animation and video conversion
telegram_api.py            Telegram HTTP client and bounded downloads
store.py                   SQLite packs, preferences and persistent queue
config.py                  Environment configuration
service.py                 Optional macOS LaunchAgent management
deploy/stickers-tg.service  Linux systemd unit
scripts/check_live.py      Optional live Telegram smoke test
tests/                     Offline tests with real media conversion
```

## Official documentation

- [Creating sticker packs](https://core.telegram.org/bots/api#createnewstickerset)
- [Adding stickers](https://core.telegram.org/bots/api#addstickertoset)
- [Renaming packs](https://core.telegram.org/bots/api#setstickersettitle)
- [Sticker requirements](https://core.telegram.org/stickers)
- [Mixed-format packs](https://core.telegram.org/api/stickers)
- [File downloads](https://core.telegram.org/bots/api#getfile)
