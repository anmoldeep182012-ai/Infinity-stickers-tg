# Infinity Stickers

Infinity Stickers is the Infinity X Bots sticker, emoji and video-sticker bot, based on [LyoSU/fStikBot](https://github.com/LyoSU/fStikBot).

Bot: [@InfinityStickersBot](https://t.me/InfinityStickersBot)

## Features

- Create, edit and copy sticker, custom-emoji and video packs.
- Search stickers through inline mode and the public catalog features.
- Frame, mosaic, round-video and background-removal tools.
- Collaborative pack editing, group-mode packs and boost tools.
- Admin tools and broadcast workflows.

## Runtime

Node.js 24, Telegraf, gram.js, MongoDB, Redis/Bull and Sharp. Docker Compose runs the bot with its own MongoDB and Redis services.

## Configuration

The production `.env` is intentionally retained from the previous Infinity Stickers deployment and contains `TELEGRAM_BOT_TOKEN`. The Compose file maps that existing key into the upstream `BOT_TOKEN` and `MAIN_BOT_TOKEN` variables without rewriting `.env`. MongoDB and Redis are configured internally by Compose. Optional MTProto and Tenor keys can be added to `.env` later when those features are configured.

`config.json` is local-only and ignored by Git. Copy `config.example.json` to `config.json`, then set `mainAdminId` and `logChatId` to Infinity-owned IDs before using admin commands or external log delivery. They default to `0` so the upstream maintainer's private IDs are never reused.

Start with `docker compose -p infinity-stickers up -d --build`; inspect with `docker compose -p infinity-stickers logs -f fstikbot`.

## Upstream and license

The application code is sourced from [LyoSU/fStikBot](https://github.com/LyoSU/fStikBot). Its upstream [PolyForm Noncommercial 1.0.0 license](LICENSE) is retained. Commercial use requires separate permission from the upstream author.
