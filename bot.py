import asyncio
import contextlib
import fcntl
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import re
import shutil
import signal
import tempfile
import time

import emoji
from PIL import Image

from config import ROOT
from media import ConversionError, convert
from store import Store
from telegram_api import APIError, MAX_DOWNLOAD, Telegram

log = logging.getLogger('stickers')
MEDIA_TMP = Path(os.environ.get('STICKER_TMP_DIR', str(ROOT / 'data' / 'tmp')))
HELP = '''Send images, GIFs or videos: I convert them and add them to the active pack automatically. You can send several files in a row or an album.

/packs — choose a pack with buttons
/new Name — create and select another pack
/rename Name — rename the active pack
/current — open the active pack
/help — show these instructions

You do not need @Stickers. Images and animations can share a pack. If a pack fills up, I create the next one automatically.

For the best quality, send images as files/documents to avoid Telegram photo compression. I preserve aspect ratio and transparency; I do not remove backgrounds automatically.

GIFs and videos: up to 3 seconds, without audio. Longer clips use the first 3 seconds. Write start=5 in the caption to use the segment beginning at second 5. Include an emoji in the caption to associate it with the sticker; otherwise I use 🙂.

Files can be up to 20 MB. I can only edit packs created by this bot. Forward stickers from other packs to build your own copy.'''


def extract_media(message):
    if message.get('photo'):
        return {**message['photo'][-1], 'kind': 'photo'}
    for key in ('animation', 'video', 'document', 'sticker', 'video_note'):
        if message.get(key):
            return {**message[key], 'kind': key}
    return None


def parse_caption(caption):
    start = 0.0
    match = re.search(r'\bstart\s*=\s*(\d+(?:[.,]\d+)?)', caption, re.I)
    if match:
        start = float(match.group(1).replace(',', '.'))
        if not math.isfinite(start) or start > 3600:
            raise ConversionError('Choose a start time between 0 and 3600 seconds, for example start=5.')
    emojis = list(dict.fromkeys(item['emoji'] for item in emoji.emoji_list(caption)))[:20]
    return start, emojis or ['🙂']


class Bot:
    def __init__(self, api, store, username, allowed_uid=None):
        self.api, self.store, self.username = api, store, username
        self.allowed_uid = allowed_uid
        self.wake = asyncio.Event()

    def default_pack(self, user):
        return self.store.active(user['id']) or self.store.new_pack(
            user['id'], (f"{user['first_name']}'s stickers" if user.get('first_name') else 'My stickers')[:64], self.username)

    @staticmethod
    def main_menu():
        return {'inline_keyboard': [
            [{'text': '✦ Create Pack', 'callback_data': 'new:0'},
             {'text': '▣ My Packs', 'callback_data': 'packs:0'}],
            [{'text': '✧ Sticker Tools', 'callback_data': 'tools:0'},
             {'text': '？ Help', 'callback_data': 'help:0'}]
        ]}

    async def show_home(self, chat):
        await self.api.message(
            chat,
            '♾️ INFINITY STICKERS\nYour personal Telegram Sticker Studio.\n\n'
            'Create mixed-format packs and manage your stickers in one place.\n\n'
            'Send a photo, image file, GIF, video or existing sticker to add it to your active pack.',
            reply_markup=self.main_menu())

    @staticmethod
    def pack_buttons(pack):
        buttons = []
        if pack['created']:
            buttons.append([{'text': '📦 Open pack', 'url': f"https://t.me/addstickers/{pack['name']}"}])
        buttons.append([{'text': 'Switch pack', 'callback_data': 'packs:0'}])
        buttons.append([{'text': '✏️ Rename pack', 'callback_data': f"rename:{pack['id']}"}])
        buttons.append([{'text': '⌂ Main Menu', 'callback_data': 'home:0'}])
        return {'inline_keyboard': buttons}

    async def rename_pack(self, uid, chat, pack_id, title):
        pack = self.store.pack(pack_id)
        if not pack or pack['user_id'] != uid:
            return
        title = title.strip()
        if not 1 <= len(title) <= 64:
            await self.api.message(chat, 'The name must be between 1 and 64 characters. Use /rename New name.')
            return
        if pack['created']:
            await self.api.call('setStickerSetTitle', name=pack['name'], title=title)
        pack = self.store.rename_pack(pack_id, title)
        await self.api.message(chat, f"✓ New name: {pack['title']}.", reply_markup=self.pack_buttons(pack))

    async def show_packs(self, uid, chat, page=0):
        packs = self.store.packs(uid)
        if not packs:
            await self.api.message(chat, 'Send a file to create your first pack, or use /new Name.')
            return
        page = max(0, min(page, (len(packs) - 1) // 8))
        active = self.store.active(uid)
        rows = [[{'text': ('✓ ' if active and p['id'] == active['id'] else '') + p['title'],
                  'callback_data': f"select:{p['id']}"}] for p in packs[page * 8:page * 8 + 8]]
        nav = []
        if page:
            nav.append({'text': '←', 'callback_data': f'packs:{page - 1}'})
        if (page + 1) * 8 < len(packs):
            nav.append({'text': '→', 'callback_data': f'packs:{page + 1}'})
        if nav:
            rows.append(nav)
        rows.append([{'text': '✦ Create Pack', 'callback_data': 'new:0'},
                     {'text': '⌂ Main Menu', 'callback_data': 'home:0'}])
        await self.api.message(chat, 'MY PACKS\nChoose which pack receives your next stickers.',
                               reply_markup={'inline_keyboard': rows})

    async def handle(self, update):
        callback = update.get('callback_query')
        message = (callback.get('message') if callback else update.get('message')) or {}
        user = (callback.get('from') if callback else message.get('from')) or {}
        chat = message.get('chat', {})
        if not user or chat.get('type') != 'private':
            if callback:
                await self.api.call('answerCallbackQuery', callback_query_id=callback['id'])
            return
        uid, chat_id = user['id'], chat['id']
        if self.allowed_uid and uid != self.allowed_uid:
            if callback:
                await self.api.call('answerCallbackQuery', callback_query_id=callback['id'], text='Private bot.')
            else:
                await self.api.message(chat_id, 'This bot is private.')
            return
        if callback:
            await self.api.call('answerCallbackQuery', callback_query_id=callback['id'])
            action, _, value = callback.get('data', '').partition(':')
            if not value.isdigit():
                return
            if action == 'home':
                await self.show_home(chat_id)
            elif action == 'new':
                await self.api.message(
                    chat_id, '✦ Create a sticker pack\n\nSend me a name for your new pack.',
                    reply_markup={'force_reply': True, 'input_field_placeholder': 'My sticker pack'})
            elif action == 'tools':
                await self.api.message(
                    chat_id,
                    '✧ STICKER TOOLS\n\n'
                    'Static: PNG / WEBP / photos\n'
                    'Animated: GIF / APNG / animated WEBP / TGS\n'
                    'Video: MP4 and supported video files\n\n'
                    'Send media directly in this chat. Add an emoji in the caption to assign it to the sticker. '
                    'Use start=5 in a video or GIF caption to choose a starting point.\n\n'
                    'Tip: send images as files to preserve original quality.',
                    reply_markup={'inline_keyboard': [[{'text': '⌂ Main Menu', 'callback_data': 'home:0'}]]})
            elif action == 'help':
                await self.api.message(
                    chat_id, HELP,
                    reply_markup={'inline_keyboard': [[{'text': '⌂ Main Menu', 'callback_data': 'home:0'}]]})
            elif action == 'packs':
                await self.show_packs(uid, chat_id, int(value))
            elif action == 'select':
                pack = self.store.select(uid, int(value))
                if pack:
                    await self.api.message(chat_id, f"✓ Active pack: {pack['title']}. Send me your files.",
                                           reply_markup=self.pack_buttons(pack))
            elif action == 'rename':
                pack = self.store.pack(int(value))
                if pack and pack['user_id'] == uid:
                    await self.api.message(chat_id, f"✏️ Enter the new name for pack #{pack['id']}: {pack['title']}",
                                           reply_markup={'force_reply': True, 'input_field_placeholder': 'New pack name'})
            return
        text = message.get('text', '').strip()
        reply = message.get('reply_to_message', {})
        create_prompt = reply.get('text', '').startswith('✦ Create a sticker pack')
        if (text and not text.startswith('/') and create_prompt
                and reply.get('from', {}).get('is_bot')
                and reply.get('from', {}).get('username', '').lower() == self.username.lower()):
            try:
                pack = self.store.new_pack(uid, text, self.username)
            except ValueError:
                await self.api.message(chat_id, 'Could not create that pack. Please use a name between 1 and 64 characters.')
                return
            await self.api.message(chat_id, f"✓ Pack created: {pack['title']}\nSend your first sticker to publish it.",
                                   reply_markup=self.pack_buttons(pack))
            return
        prompt = re.match(r'✏️ Enter the new name for pack #(\d+):', reply.get('text', ''))
        if (text and not text.startswith('/') and prompt
                and reply.get('from', {}).get('is_bot')
                and reply.get('from', {}).get('username', '').lower() == self.username.lower()):
            await self.rename_pack(uid, chat_id, int(prompt.group(1)), text)
            return
        command, _, arg = text.partition(' ')
        command = command.split('@')[0].lower()
        if command == '/start' or command == '/menu':
            self.default_pack(user)
            await self.show_home(chat_id)
        elif command == '/help':
            await self.api.message(chat_id, HELP,
                                   reply_markup={'inline_keyboard': [[{'text': '⌂ Main Menu', 'callback_data': 'home:0'}]]})
        elif command == '/new':
            if not arg.strip():
                await self.api.message(chat_id, 'Enter a name: /new My memes')
            else:
                try:
                    pack = self.store.new_pack(uid, arg.strip(), self.username)
                except ValueError:
                    await self.api.message(chat_id, 'Pack names must contain between 1 and 64 characters.')
                    return
                await self.api.message(chat_id, f"✓ {pack['title']}. Send the first file to publish it.",
                                       reply_markup=self.pack_buttons(pack))
        elif command == '/packs':
            await self.show_packs(uid, chat_id)
        elif command == '/rename':
            if not arg.strip():
                pack = self.default_pack(user)
                await self.api.message(chat_id, f"✏️ Enter the new name for pack #{pack['id']}: {pack['title']}",
                                       reply_markup={'force_reply': True, 'input_field_placeholder': 'New pack name'})
            else:
                pack = self.default_pack(user)
                await self.rename_pack(uid, chat_id, pack['id'], arg)
        elif command == '/current':
            pack = self.default_pack(user)
            suffix = '' if pack['created'] else '\nIt will be published when you send the first file.'
            await self.api.message(chat_id, f"Active pack: {pack['title']}{suffix}",
                                   reply_markup=self.pack_buttons(pack))
        else:
            media = extract_media(message)
            if not media:
                await self.api.message(chat_id, 'Send an image, GIF or video. Use /packs to switch packs.')
                return
            if media.get('file_size', 0) > MAX_DOWNLOAD:
                await self.api.message(chat_id, 'The file exceeds 20 MB. Send a smaller version or a shorter clip.')
                return
            pack = self.default_pack(user)
            if self.store.enqueue(update['update_id'], uid, chat_id, pack['id'], media, message.get('caption', '')):
                self.wake.set()

    async def put_in_pack(self, job, sticker):
        pack = self.store.pack(job['pack_id'])
        if not pack['created']:
            # The name is persisted before contacting Telegram, so creation can recover after a crash.
            try:
                await self.api.call('createNewStickerSet', user_id=job['user_id'], name=pack['name'],
                                    title=pack['title'], stickers=[sticker], sticker_type='regular')
                self.store.mark_created(pack['id'])
                return self.store.pack(pack['id'])
            except APIError as exc:
                if 'name is already occupied' not in str(exc).lower() and 'short_name_occupied' not in str(exc).lower():
                    raise
                await self.api.call('getStickerSet', name=pack['name'])
                self.store.mark_created(pack['id'])
        try:
            await self.api.call('addStickerToSet', user_id=job['user_id'], name=pack['name'], sticker=sticker)
        except APIError as exc:
            if any(term in str(exc).lower() for term in ('stickers_too_much', 'too many stickers', 'sticker set is full')):
                pack = self.store.rollover(pack['id'], self.username)
                return await self.put_in_pack(self.store.db.execute('SELECT * FROM jobs WHERE id=?', (job['id'],)).fetchone(), sticker)
            raise
        return self.store.pack(pack['id'])

    async def process(self, job):
        media = json.loads(job['media'])
        start, emojis = parse_caption(job['caption'])
        uploaded, fmt, note = job['uploaded'], job['format'], job['note']
        if not uploaded:
            with tempfile.TemporaryDirectory(prefix='sticker-', dir=MEDIA_TMP) as tmp:
                directory = Path(tmp)
                source = directory / 'input'
                await self.api.download(media['file_id'], source)
                is_tgs = media.get('is_animated', False) if media['kind'] == 'sticker' else (
                    media.get('file_name', '').lower().endswith('.tgs') or media.get('mime_type') == 'application/x-tgsticker')
                result = await asyncio.to_thread(convert, source, directory, start=start, is_tgs=is_tgs)
                info = await self.api.call('uploadStickerFile', user_id=job['user_id'], sticker_format=result.format,
                                           upload=('sticker', result.path))
                uploaded, fmt, note = info['file_id'], result.format, result.note
                self.store.update_job(job['id'], uploaded=uploaded, format=fmt, note=note)
        sticker = {'sticker': uploaded, 'format': fmt, 'emoji_list': emojis}
        pack = await self.put_in_pack(job, sticker)
        # Commit before sending the receipt: reply failures must not repeat a completed mutation.
        self.store.update_job(job['id'], state='done')
        await self.api.call('sendSticker', chat_id=job['chat_id'], sticker=uploaded)
        await self.api.message(job['chat_id'], f"✓ Added to {pack['title']}." + (f'\n{note}' if note else ''),
                               reply_markup=self.pack_buttons(pack))
        log.info('Sticker added; job=%s format=%s', job['id'], fmt)

    async def safe_message(self, chat, text):
        try:
            await self.api.message(chat, text)
        except APIError:
            log.warning('Could not send job status')

    async def worker(self):
        while True:
            job = self.store.next_job()
            if not job:
                self.wake.clear()
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=2)
                except TimeoutError:
                    pass
                continue
            try:
                await self.process(job)
            except APIError as exc:
                # A notification may fail after the sticker was already committed.
                state = self.store.db.execute('SELECT state FROM jobs WHERE id=?', (job['id'],)).fetchone()[0]
                if state == 'done':
                    log.warning('Sticker saved but receipt failed; job=%s', job['id'])
                    continue
                if exc.code == 429 or exc.code >= 500:
                    attempts = job['attempts'] + 1
                    delay = max(exc.retry_after + 1, min(300, 2 ** min(attempts, 8)))
                    self.store.update_job(job['id'], attempts=attempts, retry_at=time.time() + delay,
                                          error=f'Telegram {exc.code}')
                    if attempts == 1:
                        await self.safe_message(job['chat_id'], 'Telegram is taking a while. Your file is queued and I will retry automatically.')
                else:
                    self.store.update_job(job['id'], state='failed', error=str(exc))
                    await self.safe_message(job['chat_id'], 'Could not add this file: ' + str(exc))
                log.warning('Telegram error; job=%s code=%s', job['id'], exc.code)
            except (ConversionError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
                self.store.update_job(job['id'], state='failed', error=type(exc).__name__)
                await self.safe_message(job['chat_id'], str(exc) if isinstance(exc, ConversionError) else 'The image resolution is too large.')
            except Exception as exc:
                # Exception text can contain private paths or request URLs; log the type only.
                self.store.update_job(job['id'], state='failed', error=type(exc).__name__)
                log.error('Conversion failed; job=%s type=%s', job['id'], type(exc).__name__)
                await self.safe_message(job['chat_id'], 'Could not process that file. Try PNG, GIF or MP4, or send it as a document.')
            finally:
                self.store.cleanup()

    async def poll(self):
        while True:
            try:
                updates = await self.api.call('getUpdates', offset=self.store.offset(), timeout=40,
                                               allowed_updates=['message', 'callback_query'])
                for update in updates:
                    try:
                        await self.handle(update)
                    except APIError as exc:
                        if exc.code not in (400, 403):
                            raise
                        # An expired callback or a user blocking the bot cannot stall the inbox.
                        log.warning('Update rejected; update=%s code=%s', update['update_id'], exc.code)
                    self.store.acknowledge(update['update_id'] + 1)
            except APIError as exc:
                log.warning('Polling failed; Telegram code=%s', exc.code)
                await asyncio.sleep(max(5, min(exc.retry_after, 60)))
            except Exception as exc:
                log.error('Update failed; type=%s', type(exc).__name__)
                await asyncio.sleep(5)


async def main():
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    if not token:
        raise SystemExit('Set TELEGRAM_BOT_TOKEN in .env')
    (ROOT / 'data').mkdir(parents=True, exist_ok=True)
    MEDIA_TMP.mkdir(parents=True, exist_ok=True)
    (ROOT / 'logs').mkdir(exist_ok=True)
    handler = RotatingFileHandler(ROOT / 'logs' / 'bot.log', maxBytes=256_000, backupCount=1)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    lock = (ROOT / 'data' / 'bot.lock').open('w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit('The bot is already running.') from None
    # Remove only conversion directories left behind by a crash or forced restart.
    for stale in MEDIA_TMP.glob('sticker-*'):
        if stale.is_dir() and not stale.is_symlink():
            shutil.rmtree(stale)
    api = Telegram(token)
    store = Store(ROOT / 'data' / 'bot.sqlite3')
    tasks = []
    try:
        me = await api.call('getMe')
        webhook = await api.call('getWebhookInfo')
        if webhook['url']:
            raise SystemExit('This token has an active webhook; remove it before using long polling.')
        await api.call('setMyCommands', commands=[
            {'command': 'menu', 'description': 'Open the main menu'},
            {'command': 'packs', 'description': 'Choose the active pack'},
            {'command': 'new', 'description': 'Create a pack: /new Name'},
            {'command': 'rename', 'description': 'Rename the active pack: /rename Name'},
            {'command': 'current', 'description': 'Open the active pack'},
            {'command': 'help', 'description': 'How to use the bot and get the best quality'}])
        store.cleanup()
        bot = Bot(api, store, me['username'], int(os.environ['ALLOWED_USER_ID']) if os.environ.get('ALLOWED_USER_ID') else None)
        log.info('Bot ready: @%s', me['username'])
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        tasks = [asyncio.create_task(bot.poll()), asyncio.create_task(bot.worker())]
        await stop.wait()
    except APIError as exc:
        log.error('Startup failed; Telegram code=%s', exc.code)
        raise SystemExit('Could not connect to Telegram; the service will retry.') from None
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await api.client.aclose()
        store.db.close()
        lock.close()


if __name__ == '__main__':
    os.umask(0o077)
    asyncio.run(main())
