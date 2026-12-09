import json

import pytest

from bot import Bot, parse_caption
from media import ConversionError
from store import Store
from telegram_api import APIError


class FakeAPI:
    def __init__(self):
        self.calls = []
        self.full = False
        self.occupied = False

    async def call(self, method, **kwargs):
        self.calls.append((method, kwargs))
        if method == 'createNewStickerSet' and self.occupied:
            self.occupied = False
            raise APIError('Bad Request: sticker set name is already occupied')
        if method == 'addStickerToSet' and self.full:
            self.full = False
            raise APIError('Bad Request: STICKERS_TOO_MUCH')
        return True

    async def message(self, chat, text, **kwargs):
        self.calls.append(('sendMessage', {'chat_id': chat, 'text': text, **kwargs}))


@pytest.fixture
def setup(tmp_path):
    store = Store(tmp_path / 'test.sqlite3')
    api = FakeAPI()
    bot = Bot(api, store, 'demo_bot')
    yield bot, store, api
    store.db.close()


def test_captions():
    assert parse_caption('start=1,5 😂')[0] == 1.5
    assert parse_caption('🔥🔥')[1] == ['🔥']
    assert parse_caption('')[1] == ['🙂']
    with pytest.raises(ConversionError):
        parse_caption('start=999999')


@pytest.mark.asyncio
async def test_automatic_pack_and_idempotent_queue(setup):
    bot, store, api = setup
    update = {'update_id': 1, 'message': {'from': {'id': 10, 'first_name': 'Alex'},
              'chat': {'id': 10, 'type': 'private'}, 'photo': [{'file_id': 'small'}, {'file_id': 'large'}]}}
    await bot.handle(update)
    await bot.handle(update)
    job = store.next_job()
    assert json.loads(job['media'])['file_id'] == 'large'
    assert store.db.execute('SELECT count(*) FROM jobs').fetchone()[0] == 1
    assert len(store.packs(10)) == 1
    assert store.select(20, job['pack_id']) is None


@pytest.mark.asyncio
async def test_selection_applies_only_to_future_files(setup):
    bot, store, api = setup
    pack = store.new_pack(10, 'One', 'demo_bot')
    store.enqueue(1, 10, 10, pack['id'], {'file_id': 'a'}, '')
    other = store.new_pack(10, 'Two', 'demo_bot')
    assert store.next_job()['pack_id'] == pack['id']
    assert store.active(10)['id'] == other['id']


@pytest.mark.asyncio
async def test_recover_created_pack_after_crash(setup):
    bot, store, api = setup
    pack = store.new_pack(10, 'One', 'demo_bot')
    store.enqueue(1, 10, 10, pack['id'], {}, '')
    api.occupied = True
    result = await bot.put_in_pack(store.next_job(), {'sticker': 'file', 'format': 'static', 'emoji_list': ['🙂']})
    assert result['created'] == 1
    assert [m for m, _ in api.calls] == ['createNewStickerSet', 'getStickerSet', 'addStickerToSet']


@pytest.mark.asyncio
async def test_full_pack_rolls_over_queued_files(setup):
    bot, store, api = setup
    pack = store.new_pack(10, 'One', 'demo_bot')
    store.mark_created(pack['id'])
    for job_id in (1, 2):
        store.enqueue(job_id, 10, 10, pack['id'], {}, '')
    api.full = True
    result = await bot.put_in_pack(store.next_job(), {'sticker': 'file', 'format': 'video', 'emoji_list': ['🙂']})
    assert result['id'] != pack['id']
    assert store.active(10)['id'] == result['id']
    assert {r[0] for r in store.db.execute('SELECT pack_id FROM jobs')} == {result['id']}


def test_queue_survives_restart_and_keeps_user_order(tmp_path):
    path = tmp_path / 'db'
    store = Store(path)
    pack = store.new_pack(10, 'One', 'demo_bot')
    store.enqueue(1, 10, 10, pack['id'], {}, '')
    store.enqueue(2, 10, 10, pack['id'], {}, '')
    store.update_job(1, retry_at=99999999999, uploaded='persistent-file')
    store.acknowledge(3)
    store.db.close()
    reopened = Store(path)
    assert reopened.offset() == 3
    assert reopened.next_job() is None
    reopened.update_job(1, retry_at=0)
    assert reopened.next_job()['uploaded'] == 'persistent-file'
    reopened.db.close()


def test_completed_jobs_are_not_cached(setup):
    bot, store, api = setup
    pack = store.new_pack(10, 'One', 'demo_bot')
    for job_id in (1, 2, 3):
        store.enqueue(job_id, 10, 10, pack['id'], {'file_id': 'private-media'}, 'private caption')
    store.update_job(1, state='done')
    store.update_job(2, state='failed')
    store.cleanup()
    assert [r[0] for r in store.db.execute('SELECT id FROM jobs')] == [3]
    assert store.pack(pack['id'])['title'] == 'One'


@pytest.mark.asyncio
async def test_rename_published_pack_updates_telegram_and_store(setup):
    bot, store, api = setup
    pack = store.new_pack(10, 'Before', 'demo_bot')
    store.mark_created(pack['id'])
    await bot.rename_pack(10, 10, pack['id'], 'After ✨')
    assert store.pack(pack['id'])['title'] == 'After ✨'
    assert api.calls[0] == ('setStickerSetTitle', {'name': pack['name'], 'title': 'After ✨'})
    assert store.pack(pack['id'])['name'] == pack['name']


@pytest.mark.asyncio
async def test_rename_draft_and_owner_isolation(setup):
    bot, store, api = setup
    pack = store.new_pack(10, 'Before', 'demo_bot')
    await bot.rename_pack(20, 20, pack['id'], 'Not allowed')
    assert store.pack(pack['id'])['title'] == 'Before'
    assert not api.calls
    await bot.rename_pack(10, 10, pack['id'], 'New draft')
    assert store.pack(pack['id'])['title'] == 'New draft'
    assert all(method != 'setStickerSetTitle' for method, _ in api.calls)


@pytest.mark.asyncio
async def test_document_png_is_accepted_without_treating_it_as_photo(setup):
    bot, store, api = setup
    await bot.handle({'update_id': 1, 'message': {'from': {'id': 10},
        'chat': {'id': 10, 'type': 'private'},
        'document': {'file_id': 'original-transparent-png', 'file_name': 'sticker.png', 'mime_type': 'image/png'}}})
    media = json.loads(store.next_job()['media'])
    assert media['kind'] == 'document'
    assert media['file_id'] == 'original-transparent-png'


@pytest.mark.asyncio
async def test_english_commands(setup):
    bot, store, api = setup
    message = {'from': {'id': 10, 'first_name': 'Alex'}, 'chat': {'id': 10, 'type': 'private'}}
    for update_id, text in enumerate(('/start', '/new My memes', '/rename Favorite memes', '/current', '/help'), 1):
        await bot.handle({'update_id': update_id, 'message': {**message, 'text': text}})
    assert len(store.packs(10)) == 2
    assert store.active(10)['title'] == 'Favorite memes'
    replies = [params['text'] for method, params in api.calls if method == 'sendMessage']
    assert any('Active pack: Favorite memes' in text for text in replies)
    assert '/new Name' in replies[-1]
    assert '/rename Name' in replies[-1]


@pytest.mark.asyncio
async def test_english_rename_button_reply_keeps_original_target(setup):
    bot, store, api = setup
    original = store.new_pack(10, 'Original', 'demo_bot')
    chat = {'id': 10, 'type': 'private'}
    await bot.handle({'update_id': 1, 'callback_query': {'id': 'query', 'from': {'id': 10},
        'message': {'chat': chat}, 'data': f"rename:{original['id']}"}})
    prompt = api.calls[-1][1]['text']
    other = store.new_pack(10, 'Other', 'demo_bot')
    await bot.handle({'update_id': 2, 'message': {'from': {'id': 10}, 'chat': chat,
        'text': 'Renamed original', 'reply_to_message': {'text': prompt,
        'from': {'is_bot': True, 'username': 'demo_bot'}}}})
    assert store.pack(original['id'])['title'] == 'Renamed original'
    assert store.active(10)['id'] == other['id']

@pytest.mark.asyncio
async def test_start_opens_infinity_stickers_main_menu(setup):
    bot, store, api = setup
    await bot.handle({'update_id': 1, 'message': {
        'from': {'id': 10, 'first_name': 'Alex'},
        'chat': {'id': 10, 'type': 'private'}, 'text': '/start'
    }})
    message = next(params for method, params in api.calls if method == 'sendMessage')
    assert 'INFINITY STICKERS' in message['text']
    buttons = message['reply_markup']['inline_keyboard']
    assert {button['callback_data'] for row in buttons for button in row} == {
        'new:0', 'packs:0', 'tools:0', 'help:0'
    }


@pytest.mark.asyncio
async def test_create_pack_from_main_menu_prompt(setup):
    bot, store, api = setup
    chat = {'id': 10, 'type': 'private'}
    await bot.handle({'update_id': 1, 'callback_query': {
        'id': 'query', 'from': {'id': 10},
        'message': {'chat': chat}, 'data': 'new:0'
    }})
    prompt = next(params for method, params in api.calls
                  if method == 'sendMessage' and 'Create a sticker pack' in params['text'])
    await bot.handle({'update_id': 2, 'message': {
        'from': {'id': 10}, 'chat': chat, 'text': 'Reaction Pack',
        'reply_to_message': {'text': prompt['text'],
                             'from': {'is_bot': True, 'username': 'demo_bot'}}
    }})
    assert store.active(10)['title'] == 'Reaction Pack'
    assert len(store.packs(10)) == 1

def test_pack_title_validation(setup):
    bot, store, api = setup
    with pytest.raises(ValueError):
        store.new_pack(10, '   ', 'demo_bot')
    with pytest.raises(ValueError):
        store.new_pack(10, 'x' * 65, 'demo_bot')
    with pytest.raises(ValueError):
        store.new_pack(10, 'Valid title', 'invalid username')


@pytest.mark.asyncio
async def test_new_command_reports_invalid_title_without_crashing(setup):
    bot, store, api = setup
    await bot.handle({'update_id': 1, 'message': {
        'from': {'id': 10}, 'chat': {'id': 10, 'type': 'private'},
        'text': '/new ' + ('x' * 65)
    }})
    assert store.packs(10) == []
    assert any('between 1 and 64' in params['text']
               for method, params in api.calls if method == 'sendMessage')

