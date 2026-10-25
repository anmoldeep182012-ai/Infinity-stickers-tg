"""Opt-in live smoke test: use an existing bot user's ID, create then delete a test set."""
import asyncio
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import os
from config import ROOT
from PIL import Image, ImageDraw
from media import convert
from telegram_api import Telegram


async def main():
    db = sqlite3.connect(ROOT / 'data' / 'bot.sqlite3')
    row = db.execute('SELECT id FROM users ORDER BY id LIMIT 1').fetchone()
    db.close()
    if not row:
        raise SystemExit('Start a chat with the bot in Telegram first.')
    api = Telegram(os.environ['TELEGRAM_BOT_TOKEN'])
    created = False
    name = None
    try:
        me = await api.call('getMe')
        name = f'test{secrets.token_hex(6)}_by_{me["username"]}'
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            source = directory / 'input.png'
            image = Image.new('RGBA', (512, 512))
            ImageDraw.Draw(image).ellipse((80, 80, 432, 432), fill=(60, 150, 240, 255))
            image.save(source)
            static = convert(source, directory)
            uploaded = await api.call('uploadStickerFile', user_id=row[0], sticker_format='static',
                                      upload=('sticker', static.path))
            sticker = {'sticker': uploaded['file_id'], 'format': 'static', 'emoji_list': ['🙂']}
            await api.call('createNewStickerSet', user_id=row[0], name=name,
                            title='Temporary smoke test', stickers=[sticker])
            created = True
            await api.call('setStickerSetTitle', name=name, title='Renamed temporary test')
            frames = []
            for x in (40, 180, 320):
                frame = Image.new('RGBA', (512, 512))
                ImageDraw.Draw(frame).ellipse((x, 180, x + 120, 300), fill='red')
                frames.append(frame)
            animation = directory / 'input.apng'
            frames[0].save(animation, format='PNG', save_all=True, append_images=frames[1:], duration=150, loop=0)
            video = convert(animation, directory)
            uploaded_video = await api.call('uploadStickerFile', user_id=row[0], sticker_format='video',
                                            upload=('sticker', video.path))
            video_sticker = {'sticker': uploaded_video['file_id'], 'format': 'video', 'emoji_list': ['🙂']}
            await api.call('addStickerToSet', user_id=row[0], name=name, sticker=video_sticker)
            await api.call('addStickerToSet', user_id=row[0], name=name, sticker=video_sticker)
            pack = await api.call('getStickerSet', name=name)
            assert len(pack['stickers']) == 2, 'Telegram did not deduplicate identical sticker'
            assert pack['title'] == 'Renamed temporary test'
            assert any(s['is_video'] for s in pack['stickers'])
            assert any(not s['is_video'] for s in pack['stickers'])
            print(json.dumps({'live_api': 'PASS', 'mixed_formats': True, 'idempotent_add': True, 'rename': True,
                              'static_bytes': static.path.stat().st_size, 'video_bytes': video.path.stat().st_size}))
    finally:
        if created:
            await api.call('deleteStickerSet', name=name)
            print('Temporary test pack deleted.')
        await api.client.aclose()


if __name__ == '__main__':
    asyncio.run(main())
