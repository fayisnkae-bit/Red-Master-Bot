"""The bot's chats, tested with a pretend Telegram. Needs MONGO_TEST_URI, like test_film_app.py."""
import asyncio
import base64
import inspect
import io
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime
from types import SimpleNamespace as N
from urllib.parse import parse_qs, urlparse
from pyrogram.errors import BadRequest
import pytest

URI = os.environ.get('MONGO_TEST_URI', '')
pytestmark = pytest.mark.skipif('127.0.0.1' not in URI, reason='MONGO_TEST_URI must be on 127.0.0.1')
BOSS, ANU, BEN, GROUP, CHANNEL, LOG = 11111, 22222, 33333, -1005, -1007, -1009
if '127.0.0.1' in URI:
    os.environ.update(BOT_TOKEN='1:secret', ADMINS=str(BOSS), CHANNELS='-1001', LOG_CHANNEL=str(LOG), API_ID='1', API_HASH='x', REQ_CHANNEL=str(CHANNEL),
                      DATABASE_URI=URI, SECONDDB_URI=URI.replace('127.0.0.1', 'localhost'), DATABASE_NAME='look_test', COLLECTION_NAME='files',
                      APP_MODE='admins', APP_URL='https://app.example/app', VOICE_URL='http://voice.test', VOICE_KEY='key')
    LOOP = asyncio.new_event_loop()
    asyncio.set_event_loop(LOOP)
    sys.modules.setdefault('imdb', N(Cinemagoer=lambda *a, **k: None))  # Film facts from the internet are not tested here
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from PIL import Image
    from pyrogram import enums, types
    from pyrogram.errors import PeerIdInvalid, UrlInvalid, UserNotParticipant
    from pyrogram.handlers import CallbackQueryHandler, MessageHandler
    from plugins import banned, commands, join_req, look as buttons, p_ttishow, pm_filter
    from look import chat, fans, pages, react, sounds, ui, voice
    from look.files import RECENT, caption, clean, label, read, size_text
    from look.store import seat
    from utils import temp
    from webapp import start as app_start
    from webapp.alerts import Alerts

FILES = [('a1', 'Sintel 2010 1080p English mkv', 1.2), ('a2', 'Sintel 2010 1080p Tamil mkv', 1.3), ('a3', 'Sintel 2010 720p English mkv', .65), ('a4', 'Sintel 2010 720p Tamil mkv', .7),
         ('a5', 'Sintel 2010 480p English mkv', .35), ('b1', 'Tears of Steel 2012 720p English mkv', .5), ('c1', 'Dark S01E02 720p mkv', .3), ('c2', 'Dark S01E01 720p mkv', .3)]


class Bot:
    """What Pyrogram does in these tests. `calls` holds everything, from here and from the HTTP Bot API."""
    def __init__(self):
        self.calls, self.n, self.members, self.blocked, self.api_works, self.refuse_links = [], 100, {CHANNEL: set()}, set(), True, False
        self.loop, self.executor, self.no_effects = LOOP, None, False
        self.me, self.parse_mode = N(username='Master_Test_bot'), enums.ParseMode.DEFAULT

    def note(self, method, **fields):
        self.n += 1
        self.calls.append(N(method=method, id=self.n, sent=fields.get('text'), **fields))
        if isinstance(fields.get('text'), str):  # `sent` has the heavy letters, `text` is easy to compare
            self.calls[-1].text = re.sub('[\U0001d5d4-\U0001d607\U0001d7ec-\U0001d7f5]', lambda x: unicodedata.normalize('NFKC', x[0]), fields['text'])
        return N(id=self.n, photo=None, media=None)

    async def api(self, request):
        assert request.match_info['token'] == '1:secret'
        form = await request.post()
        if request.match_info['method'] == 'answerInlineQuery':
            self.shared = json.loads(form['results'])
            return web.json_response({'ok': self.api_works, 'result': True, 'description': 'no'})
        if not self.api_works:
            return web.json_response({'ok': False, 'description': 'Bad Request'}, status=400)
        if self.no_effects and 'message_effect_id' in form:
            return web.json_response({'ok': False, 'description': 'Bad Request: EFFECT_ID_INVALID'}, status=400)
        fields = {k: v for k, v in form.items() if k != 'photo' or isinstance(v, str)}
        media = json.loads(fields['media']) if 'media' in fields else {}
        rows = json.loads(fields['reply_markup'])['inline_keyboard']
        assert all(row for row in rows)
        for x in (x for row in rows for x in row):
            assert len(x.get('callback_data', '').encode()) <= 64 and x['text'] and x.get('style') in ('primary', 'success', 'danger'), x
            assert not re.search(r"(?<![\w'])[a-z]", x['text']) or 'mkv' in x['text'] or 'Tears of Steel' in x['text'], x  # Each word starts with a capital letter
            assert not re.search('[\u1d00-\u1d7f\ua730\ua731\U0001d400-\U0001d7ff]', x['text']), x
            assert re.fullmatch(r'[\w-]{0,64}', x.get('url', '').partition('?start=')[2]), x
        body = form['photo'].file.read() if 'photo' in form and not isinstance(form['photo'], str) else None
        if body:
            assert Image.open(io.BytesIO(body)).size[0] == 2560
        text = fields.get('text') or fields.get('caption') or media.get('caption') or ''
        assert len(re.sub('<[^>]+>', '', text)) <= 1024
        assert not re.search(r'\w', re.sub(r'<b>.*?</b>|<code>.*?</code>|<[^>]+>', '', text, flags=re.S)), text  # All in bold
        for tag in ('b', 'a', 'blockquote', 'code'):
            assert len(re.findall(f'<{tag}[ >]', text)) == text.count(f'</{tag}>'), text
        assert not fields.get('media') or media['media'] in ('attach://photo', 'known')
        made = self.note(request.match_info['method'], chat=int(fields['chat_id']), text=text, rows=rows, picture=body or media.get('media') or fields.get('photo'),
                         party=fields.get('message_effect_id'), edits=int(fields.get('message_id', 0)), reply=json.loads(fields.get('reply_parameters', '{}')).get('message_id'))
        return web.json_response({'ok': True, 'result': {'message_id': made.id, 'photo': [{'file_id': 'known'}] if body or self.calls[-1].picture else None}})

    async def send_message(self, chat_id, text, **more):
        if chat_id in self.blocked:
            raise PeerIdInvalid
        return self.note('plain', chat=chat_id, text=text, rows=[[vars(x) for x in row] for row in getattr(more.get('reply_markup'), 'inline_keyboard', [])], more=more)

    async def send_photo(self, chat_id, photo, caption, **more):
        return self.note('plain photo', chat=chat_id, text=caption, rows=more['reply_markup'].inline_keyboard, picture=photo)

    async def send_cached_media(self, chat_id, file_id, **more):
        if chat_id in self.blocked:
            raise PeerIdInvalid
        return self.note('file', chat=chat_id, file=file_id, text=more['caption'], secure=more['protect_content'], rows=more['reply_markup'].inline_keyboard)

    async def delete_messages(self, chat_id, ids):
        self.note('delete', chat=chat_id, gone=ids)

    async def answer_callback_query(self, callback_query_id, text=None, show_alert=None, url=None, cache_time=0):
        if url and self.refuse_links:
            raise UrlInvalid
        self.note('answer', text=text, url=url, alert=show_alert)

    async def send_chat_action(self, chat_id, action):
        assert action == enums.ChatAction.TYPING

    async def download_media(self, message, in_memory):
        assert message.voice and in_memory
        return io.BytesIO(b'OggS')

    async def get_chat_member(self, chat_id, user_id):
        if user_id not in self.members[chat_id]:
            raise UserNotParticipant
        return N(status=enums.ChatMemberStatus.MEMBER)

    async def create_chat_invite_link(self, chat_id, creates_join_request):
        assert chat_id == CHANNEL and creates_join_request
        return N(invite_link='https://t.me/+join')

    async def get_chat_members_count(self, chat_id):
        return 5

    # What people do

    def user(self, user_id, name=None):
        return types.User(id=user_id, first_name=name or {BOSS: 'Boss', ANU: 'Anu <3', BEN: 'Ben', 1: 'M'}[user_id], is_bot=False, is_self=False, client=self)

    def place(self, chat_id):
        return types.Chat(id=chat_id, type=enums.ChatType.PRIVATE if chat_id > 0 else enums.ChatType.SUPERGROUP, title='Movie group', client=self)

    async def run(self, kind, update):
        self.calls.clear()
        for module in (banned, commands, join_req, buttons, p_ttishow, pm_filter):
            for thing in list(vars(module).values()):
                for handler, group in getattr(thing, 'handlers', []) if inspect.isfunction(thing) else []:
                    if group == 0 and isinstance(handler, kind) and await handler.check(self, update):
                        await handler.callback(self, update)
                        await asyncio.sleep(.01)  # Answers to buttons are not waited for
                        return list(self.calls)
        raise AssertionError('Nobody answered')

    async def write(self, user_id, text, chat_id=None, **more):
        self.n += 1
        self.last = types.Message(id=self.n, chat=self.place(chat_id or user_id), from_user=self.user(user_id), text=types.messages_and_media.message.Str(text), outgoing=False, client=self, **more)
        return await self.run(MessageHandler, self.last)

    async def speak(self, user_id, seconds=3, chat_id=None, video=False):
        self.n += 1
        self.last = types.Message(id=self.n, chat=self.place(chat_id or user_id), from_user=self.user(user_id), outgoing=False, client=self,
                                  **({'video_note': N()} if video else {'voice': types.Voice(file_id='v', file_unique_id='v', duration=seconds, file_size=9000)}))
        return await self.run(MessageHandler, self.last)

    async def press(self, user_id, data, chat_id=None, text='x', photo=True, reply_to=None, message_id=50):
        message = types.Message(id=message_id, chat=self.place(chat_id or user_id), photo=N() if photo is True else photo, text=None if photo else text, reply_to_message=reply_to, client=self)
        query = types.CallbackQuery(id='q', from_user=self.user(user_id), chat_instance='', message=message, data=data, client=self)
        return await self.run(CallbackQueryHandler, query)


def find(calls, method):
    return [c for c in calls if c.method == method]


def button(call, words):
    return next(x for row in call.rows for x in row if words in (x['text'] if isinstance(x, dict) else x.text))


def words(call):
    return [[x['text'] if isinstance(x, dict) else x.text for x in row] for row in call.rows]


def test_reading_and_labels():
    f = read('x', 'Sintel 2010 1080p Tamil mkv', 1.3 * 1024 ** 3)
    assert label(f, False) == '1080p · Tamil · 1.3 GB' and label(f, True) == 'Sintel 2010 · 1080p · Tamil · 1.3 GB'
    assert label(read('x', 'Dark S01E02 720p mkv', 300 * 1024 ** 2), True) == 'Dark · S01E02 · 720p · 300 MB'
    assert label(read('x', 'VID 20261226 WA0001 mp4', 5), True).endswith('VID 20261226 WA0001 mp4')
    assert (size_text(700 * 1024 ** 2), size_text(1024 ** 3), size_text(0), size_text(None)) == ('700 MB', '1 GB', '0 Bytes', '0 Bytes')
    assert caption('Sintel 2010 720p Tamil mkv', 700 * 1024 ** 2)['caption'] == '<b>Sintel</b> (2010)\n720p · Tamil · 700 MB\n\nEnjoy the film! 🍿'
    assert '<b>a &lt;b&gt;' in caption('a <b> [x]', 5, video=False)['caption'] and caption(None, 5, video=False)['caption'] == '<b>Your file</b>\n5 Bytes'
    assert clean('Spider-Man (2002) [x] *') == 'Spider Man 2002 x'


def test_sounds():
    films = [('Venom', 2018), ('The Mummy', 1999), ('Tears of Steel', 2012), ('Sintel', 2010), ('Drishyam', 2013), ('Drishyam 2', 2021), ('Vikram', 2022)]

    def said(*heard):
        sure, places = sounds.find(heard, films)
        return sure, [films[i][0] for i in places]
    assert said('Tears of Steel, 2012', 'टेर्स अबस्टील, 2012') == (True, ['Tears of Steel'])
    assert said('Send me Sintel movie, please.')[0] and said('വിക്രം സിനിമ വേണം') == (True, ['Vikram'])
    # "venam" (I want) is not the film Venom, and "muvi" is not The Mummy
    sure, names = said('The Aesop is still cinema venom.', 'वी एर सोबस्टील सिनिमा वेनम', 'THE AIR SOAP IS STILL CINEMA VENOM')
    assert not sure and names[0] == 'Tears of Steel'
    assert said('Venom') == (True, ['Venom']) and said('Mugget your soft steel mumi chahe', 'मुहेत यर सबस्टील मुमी चाहे')[1] == ['Tears of Steel']
    assert said('Drishyam 2')[1][0] == 'Drishyam 2' and said('Drishyam')[1][0] == 'Drishyam'
    assert not said('Tears of Steel 1999')[0]  # Another year is another film
    assert said('hello how are you today') == said('') == said() == said('༲༲ ༳ི ༳') == (False, [])
    many = [(f'{a} {n}', 2000) for a, _ in films for n in range(300)] + [('Interstellar', 2014)]
    assert many[sounds.find(['interstellar movie'], many)[1][0]][0] == 'Interstellar'


async def by_voice(bot, films):
    now = {}

    async def worker(request):
        assert request.headers['Authorization'] == 'Bearer key'
        if request.content_type == 'application/json':
            assert (await request.json())['texts'] == now['heard']
            return web.json_response({'name': now['name']})
        assert request.content_type == 'audio/ogg' and await request.read() == b'OggS'
        return web.json_response({'heard': now['heard']}, status=now['status'])
    site = web.Application()
    site.router.add_post('/', worker)
    server = TestServer(site)
    await server.start_server()
    voice.VOICE_URL = str(server.make_url('/'))

    async def say(*heard, user=BOSS, name='', status=200, **more):
        now.update(heard=list(heard), name=name, status=status)
        return await bot.speak(user, **more)
    try:
        assert '🎤 Or say it in a voice message' in find(await bot.write(BOSS, '/start'), 'sendPhoto')[0].text
        # One file: it comes right away, in one message
        calls = await say('Tears of Steel, 2012')
        assert [c.method for c in calls] == ['file'] and calls[0].file == 'b1' and 'You said: Tears of Steel' in calls[0].text and 'Enjoy the film' in calls[0].text
        # More files: they choose
        call = (await say('Sintel'))[0]  # It has no picture in this test
        assert 'You said: Sintel' in call.text and '5 files found. Choose one.' in call.text and button(call, '1080p · Tamil')
        assert may((await bot.press(BOSS, button(call, 'Quality')['callback_data'], photo=False))[1:], '720p · 2')
        # Not certain: nothing is sent before they tap
        calls = await say('The Aesop is still cinema venom.', 'वी एर सोबस्टील सिनिमा वेनम')
        assert len(calls) == 1 and 'Did you mean' in calls[0].text
        spoken, data = bot.last, button(calls[0], 'Tears of Steel (2012)')['callback_data']
        calls = await bot.press(BOSS, data, reply_to=spoken)
        assert find(calls, 'file')[0].file == 'b1' and find(calls, 'delete')
        assert may([c for c in await bot.press(BOSS, data[:data.rindex('#') + 1], reply_to=spoken) if hasattr(c, 'rows')], 'Write The Name')
        # Files outside the film list, and films that are not here
        call = (await say('dark season one', name='Dark'))[0]
        assert 'You said: Dark' in call.text and '2 files found' in call.text
        call = find(await say('film q', name='Film Q 2026'), 'sendPhoto')[0]
        assert 'You said: Film Q 2026' in call.text and button(call, 'Tell Me')
        # People who did not join the channel are asked first
        assert 'Join' in str(words(find(await say('Tears of Steel', user=BEN), 'sendPhoto')[0]))
        # Nothing was heard, too long, the service is resting, too many
        for heard in ((), ('good morning',)):
            call = (await say(*heard))[0]
            assert 'I could not hear a movie name' in call.text and button(call, 'Write The Name')['callback_data'] == 'find'
        assert 'too long' in (await say('Sintel', seconds=31))[0].text
        assert 'resting' in (await say('Sintel', status=503))[0].text
        voice.asked[BOSS] = [time.time()] * voice.PER_HOUR
        assert 'try again in an hour' in (await say('Sintel'))[0].text
        # A round video by mistake: the bot tells how to change the button
        assert 'Tap the camera button once' in (await bot.speak(BOSS, video=True))[0].text
        # Voices in groups are people talking
        with pytest.raises(AssertionError, match='Nobody answered'):
            await say('Sintel', chat_id=GROUP)
    finally:
        voice.asked.clear()
        await server.close()


def test_everything():
    LOOP.run_until_complete(everything())


async def everything():
    from database.ia_filterdb import Media, db
    from database.join_reqs import JoinReqs
    from database.users_chats_db import db as people
    bot = Bot()
    site = web.Application()
    site.router.add_post('/bot{token}/{method}', bot.api)
    server = TestServer(site)
    await server.start_server()
    ui.API = str(server.make_url('')).rstrip('/')
    client = Media.collection.database.client
    await client.drop_database('look_test')
    chat.SOURCES[1] = db.files2  # Both addresses are one database here, so the second list of files gets its own name
    await JoinReqs().col.delete_many({})
    temp.ME, temp.U_NAME, temp.B_NAME = 1, 'Master_Test_bot', 'M'
    try:
        await Media.collection.insert_many([{'_id': i, 'file_name': n, 'file_size': int(s * 1024 ** 3), 'mime_type': 'video/x-matroska', 'file_type': 'document', 'caption': None} for i, n, s in FILES])

        # The app is off: the bot works, without the film list
        assert not may(await bot.write(BEN, '/start'), 'New Movies')
        await app_start.start_app(bot, web.Application())
        for task in (bot.app_task, bot.alert_task, bot.wait_task):
            task.cancel()
        films = temp.APP
        await films.sync()
        sintel = next(f for f in films.films.values() if f['title'] == 'Sintel')
        assert len(films.shown()) == 3  # Two films and a series

        # 1. Welcome
        call = find(await bot.write(BOSS, '/start'), 'sendPhoto')[0]
        assert '👤 Guest: Boss\n' in call.text and '𝗚𝘂𝗲𝘀𝘁' in call.sent and words(call) == [['🕵️ Take Your Mysterious Card 🎁'], ['🔍 Search Movies', '🆕 New Movies'], ['🔔 My Alerts', '📁 My Saved Movies'], ['🎬 Movie Group', '🔥 New OTT Movies'], ['💡 Help', '➕ Add To Group']]
        assert button(call, 'Mysterious')['style'] == button(call, 'Search')['style'] == 'primary'
        site_call = find(await bot.write(BOSS, '/website'), 'sendMessage')[0]  # The website is in the menu
        assert button(site_call, 'Open Movie')['web_app']['url'] == 'https://app.example/app' and button(site_call, 'Open Movie')['style'] == 'danger'
        assert button(call, 'Help')['style'] == button(call, 'Add To Group')['style'] == 'danger'
        # Start is one message. The button some people still have under the typing box keeps working.
        assert [c.method for c in await bot.write(BOSS, '/start')] == ['sendPhoto']
        assert len(await bot.write(BOSS, '📺 Open Movie Website 🍿')) == 1 and button(bot.calls[0], 'Open Movies')['web_app']
        call = find(await bot.write(ANU, '/start'), 'sendPhoto')[0]
        assert 'Anu &lt;3' in call.text and not may([call], 'Open Movies Website') and may([call], 'My Alerts') and call.picture == 'known'  # Uploaded once
        assert find(await bot.write(ANU, '/start hi'), 'sendPhoto') and 'Write the movie name here' in find(await bot.write(ANU, '/start help'), 'sendPhoto')[0].text
        assert find(await bot.press(ANU, 'find'), 'plain')[0].more['reply_markup'].placeholder
        await by_voice(bot, films)
        # The list behind /
        assert (await bot.write(ANU, '/search'))[0].more['reply_markup'].placeholder
        call = (await bot.write(ANU, '/search', GROUP))[0]
        assert call.more['reply_markup'].selective and call.more['reply_to_message_id']
        typed = [(await bot.write(ANU, x, GROUP))[-1] for x in ('Sintel', '/search Sintel')]
        assert typed[0].text == typed[1].text and len(typed[0].rows) == len(typed[1].rows) > 1
        assert button((await bot.write(BOSS, '/website'))[0], 'Open Movies')['web_app']
        assert button((await bot.write(BOSS, '/website', GROUP))[0], 'Open Movies')['url'].endswith('?start=website')
        assert button((await bot.write(BOSS, '/start website'))[0], 'Open Movies')['web_app']
        assert 'not open' in (await bot.write(ANU, '/website'))[0].text and not bot.calls[0].rows

        # 2. New films
        call = find(await bot.press(ANU, 'new#0#'), 'editMessageMedia')[0]
        assert call.edits == 50 and 'New This Week' in call.text and 'Sintel (2010) · English, Tamil' in call.text and words(call)[0] == ['1', '2'] and ['🌐 Language'] in words(call)
        assert words(find(await bot.press(ANU, 'nl#'), 'editMessageReplyMarkup')[0]) == [['✅ All Languages'], ['English', 'Tamil'], ['‹ Back']]
        call = find(await bot.press(ANU, 'new#0#ta'), 'editMessageMedia')[0]
        assert 'Tears' not in call.text and button(call, '1')['callback_data'] == f"film#{sintel['_id']}#new#0#ta"
        call = find(await bot.press(ANU, button(call, '1')['callback_data']), 'editMessageMedia')[0]
        assert '5 files found' in call.text and button(call, '‹ Back')['callback_data'] == 'new#0#ta' and words(call)[1] == ['1080p · English · 1.2 GB']
        for n in range(6):
            await films.films_col.insert_one(dict(add(films, f'Film {n}', 2020 + n)))
        call = find(await bot.press(ANU, 'new#1#'), 'editMessageMedia')[0]
        assert words(call)[1] == ['‹ Back', '🌐 Language']
        for name in [f for f in films.films.values() if f['title'].startswith('Film ')]:
            await films._drop(name)

        # 3. New members: M4, M5, M6, and the same seat after coming back
        async def join(*ids):
            bot.calls.clear()
            await p_ttishow.save_group(bot, types.Message(id=9, chat=bot.place(GROUP), from_user=bot.user(ids[0]), new_chat_members=[bot.user(i) for i in ids], client=bot))
            return list(bot.calls)
        first = await join(ANU)
        call = find(first, 'sendPhoto')[0]
        assert 'Good to have you here' in call.text and words(call) == [['🤖 Start The Bot'], ['💡 How To Search', '🔥 New OTT Movies']] and isinstance(call.picture, bytes)
        second = await join(BEN)
        assert find(second, 'sendPhoto')[0].picture != call.picture and find(second, 'delete')[0].gone == call.id  # The older welcome goes away
        assert [await seat(db, GROUP, u) for u in (ANU, BEN, 44, ANU)] == [4, 5, 6, 4]
        assert sorted(await asyncio.gather(*(seat(db, -77, u) for u in range(1, 21)))) == list(range(4, 24))  # Many at once, in another group
        assert len(set(await asyncio.gather(*(seat(db, -78, 5) for _ in range(5))))) == 1
        assert 'write' in (await bot.press(ANU, 'how', GROUP))[0].text.lower()
        call = find(await join(1), 'sendMessage')[0]
        assert 'Thank you for adding me' in call.text

        # 4. Search in the group
        calls = await bot.write(ANU, 'sintel', GROUP)
        call, asked = calls[0], bot.last
        key = f'{GROUP}-{asked.id}'
        assert call.method == 'sendMessage' and call.reply == asked.id and '5 files found' in call.text and '⏳ Deleted after 10 minutes' in call.text and 'Sintel (2010)' in call.text
        assert words(call) == [['🎞 Quality', '🌐 Language'], ['1080p · English · 1.2 GB'], ['1080p · Tamil · 1.3 GB'], ['720p · English · 666 MB'], ['720p · Tamil · 717 MB'], ['480p · English · 358 MB'], ['📥 Send All To Me']]
        assert button(call, '1080p · Tamil')['url'] == 'https://t.me/Master_Test_bot?start=file_a2'
        picture = io.BytesIO()
        Image.new('RGB', (400, 600), 'navy').save(picture, 'JPEG')
        await films.set_poster(sintel['_id'], 'data:image/jpeg;base64,' + base64.b64encode(picture.getvalue()).decode())
        call = (await bot.write(ANU, 'sintel 2010', GROUP))[0]
        assert call.method == 'sendPhoto' and isinstance(call.picture, bytes) and 'Sintel (' not in call.text  # The name is on the picture
        assert (await bot.write(ANU, 'sintel 2010', GROUP))[0].picture == 'known'
        call = (await bot.write(ANU, 'dark', GROUP))[0]
        assert words(call)[:2] == [['S01E01 · 720p · 307 MB'], ['S01E02 · 720p · 307 MB']]
        call = (await bot.write(ANU, '720p', GROUP))[0]
        assert ['Tears of Steel 2012 · 720p · English · 512 MB'] in words(call)
        assert '5 files' in (await bot.write(ANU, 'please send sintel movie', GROUP))[0].text and '5 files' in (await bot.write(ANU, 'Sintel (2010)', GROUP))[0].text
        for quiet in ('/x', '!hi', '😀', '...'):
            try:
                assert not await bot.write(ANU, quiet, GROUP), quiet
            except AssertionError as e:
                assert 'Nobody' in str(e)

        # Pages, when a group shows 5 files on a page
        settings = await chat.get_settings(GROUP)
        settings['max_btn'] = False
        await db.files2.insert_many([{'_id': f'z{n}', 'file_name': f'Long Road 2020 {q} Hindi mkv', 'file_size': 9 ** 9, 'mime_type': 'video/mp4', 'file_type': 'video', 'caption': None} for n, q in enumerate(['720p'] * 7)])
        call = (await bot.write(ANU, 'long road', GROUP))[0]
        road = f'{GROUP}-{bot.last.id}'
        assert words(call)[-1] == ['‹', '1 / 2', '›'] and len(words(call)) == 7
        call = find(await bot.press(ANU, button(call, '›')['callback_data'], GROUP, photo=None), 'editMessageText')[0]
        assert words(call)[-1] == ['‹', '2 / 2', '›'] and len(words(call)) == 4
        assert 'last page' in (await bot.press(ANU, button(call, '›')['callback_data'], GROUP))[0].text
        assert (await bot.press(BEN, f'pg#{road}#0', GROUP))[0].text == chat.NOT_YOURS
        settings['max_btn'] = True

        # 5. Language and quality
        call = find(await bot.press(ANU, f'lg#{key}', GROUP), 'editMessageMedia')[0]
        assert 'Choose the language' in call.text and words(call) == [['✅ All Languages'], ['English · 3', 'Tamil · 2'], ['‹ Back To Files']]
        call = find(await bot.press(ANU, f'sl#{key}#ta', GROUP), 'editMessageMedia')[0]
        assert '2 files found · Tamil' in call.text and words(call)[0] == ['🎞 Quality', '🌐 Tamil']
        call = find(await bot.press(ANU, f'ql#{key}', GROUP), 'editMessageMedia')[0]
        assert words(call) == [['✅ All'], ['1080p · 1', '720p · 1'], ['‹ Back To Files']]
        call = find(await bot.press(ANU, f'sq#{key}#720p', GROUP), 'editMessageMedia')[0]
        assert '1 file found · 720p · Tamil' in call.text and ['720p · Tamil · 717 MB'] in words(call)
        assert '2 files' not in find(await bot.press(ANU, f'sl#{key}#en', GROUP), 'editMessageMedia')[0].text
        await bot.press(ANU, f'sq#{key}#', GROUP)
        assert 'editMessageMedia' in [c.method for c in await bot.press(ANU, f'bk#{key}', GROUP)]
        RECENT.clear()  # After a restart, the buttons still work
        assert 'Choose the language' in find(await bot.press(ANU, f'lg#{key}', GROUP, reply_to=asked), 'editMessageMedia')[0].text
        RECENT.clear()
        assert (await bot.press(ANU, f'lg#{key}', GROUP))[0].text == chat.OLD
        assert (await bot.press(ANU, 'next_1_2_3', GROUP))[0].text == chat.OLD

        call = find(await bot.press(ANU, f'lg#{key}', GROUP, photo=None, reply_to=asked), 'editMessageText')[0]  # No picture before, none now
        assert [[x['style'] for x in row] for row in call.rows] == [['success'], ['primary', 'primary'], ['danger']]

        # 6. Not found
        call = (await bot.write(ANU, 'sintal', GROUP))[0]
        assert 'No film named “Sintal”' in call.text and words(call) == [['Sintel (2010) · English, Tamil'], ['✕ None Of These']]
        ask, typo = f'{GROUP}-{bot.last.id}', bot.last
        assert (await bot.press(BEN, f"sg#{ask}#{sintel['_id']}", GROUP))[0].text == chat.NOT_YOURS
        calls = await bot.press(ANU, f"sg#{ask}#{sintel['_id']}", GROUP, photo=None, reply_to=typo)
        assert '5 files found' in find(calls, 'sendPhoto')[0].text and find(calls, 'delete')[0].gone == 50
        await bot.write(ANU, 'sintal', GROUP)
        ask, typo = f'{GROUP}-{bot.last.id}', bot.last
        calls = await bot.press(ANU, f'sg#{ask}#', GROUP, photo=None, reply_to=typo)
        assert 'I can message you when it is added' in find(calls, 'sendPhoto')[0].text
        call = (await bot.write(ANU, 'Film X 2026', GROUP))[0]
        ask, asked = f'{GROUP}-{bot.last.id}', bot.last
        assert call.method == 'sendPhoto' and isinstance(call.picture, bytes) and 'waiting' not in call.text and words(call) == [['🔍 Check Spelling'], ['🔔 Tell Me When Added'], ['✕ Close']]
        assert 'Film+X+2026' in button(call, 'Spelling')['url'] and button(call, 'Tell Me')['style'] == 'success' and button(call, 'Close')['style'] == 'danger'
        calls = await bot.press(ANU, f'wait#{ask}', GROUP, reply_to=asked)
        call = find(calls, 'editMessageMedia')[0]
        assert 'Anu &lt;3</b></a><b>, I will message' in call.text and isinstance(call.picture, bytes)  # Its own picture
        assert 'I will message you when Film X (2026)' in calls[0].text and button(call, '✅ I Will Message You')['style'] == 'success' and '1 person is waiting' in call.text
        assert 'I will message you when it is added' in (await bot.press(ANU, f'wait#{ask}', GROUP))[0].text
        calls = await bot.press(BEN, f'wait#{ask}', GROUP, reply_to=asked)
        call = find(calls, 'editMessageCaption')[0]
        assert '2 people are waiting' in call.text and may([call], '✅ I Will Message You')  # The message is Anu's, and Anu still waits
        await people.delete_user(BEN)  # Someone who never started the bot is taken there first
        await temp.WAITS.remove(BEN, temp.WAITS.key('Film X', 2026))
        url = (await bot.press(BEN, f'wait#{ask}', GROUP, reply_to=asked))[0].url
        assert url == f'https://t.me/Master_Test_bot?start=wait_{ask}'
        assert 'I will message you when</b> <b>Film X (2026) is added' in find(await bot.write(BEN, f'/start wait_{ask}'), 'sendMessage')[0].text
        assert not find(await bot.press(BEN, f'shut#{ask}', GROUP), 'delete') and find(await bot.press(ANU, f'shut#{ask}', GROUP), 'delete')
        assert (await bot.write(ANU, 'പുലി', GROUP))[0].picture and 'പുലി' in bot.calls[0].text
        assert not await bot.write(ANU, 'hello everyone how are you all doing today my friends', GROUP)
        # The film arrives
        assert await temp.WAITS.check() == 0
        await Media.collection.insert_one({'_id': 'x1', 'file_name': 'Film X 2026 720p Tamil mkv', 'file_size': 7 ** 9, 'mime_type': 'video/mp4', 'file_type': 'video', 'caption': None})
        await films.sync()
        bot.calls.clear()
        assert await temp.WAITS.check() == 2 and await temp.WAITS.check() == 0
        assert {c.chat for c in bot.calls} == {ANU, BEN} and '🔔 Film X (2026) is here!' in bot.calls[0].text
        got = button(bot.calls[0], 'Get The Movie')
        call = find(await bot.press(ANU, got['callback_data'], photo=None), 'sendMessage')[0]
        assert ['720p · Tamil · 38 MB'] in words(call) and button(call, '720p')['callback_data'] == 'file#x1'
        await temp.WAITS.add(ANU, 'Filmy Xy 3', None)
        assert temp.WAITS.match({'norm': 'pulimurugan', 'year': None}, {}, [('pulimurukan', {'year': 2016})]) and not temp.WAITS.match({'norm': 'pushpa2', 'year': None}, {}, [('pushpa3', {'year': 2016})])

        # 9. Joining the channel first
        calls = await bot.write(ANU, '/start filep_a4')
        call = find(calls, 'sendPhoto')[0]
        assert '🎬 Sintel (2010) · 720p · Tamil' in call.text and 'Request to join' in call.text and 'താഴെയുള്ള' in call.text and words(call) == [['📢 Join Channel & Get File']]
        assert button(call, 'Join')['url'] == 'https://t.me/+join' and not find(calls, 'file')
        newer = await bot.write(ANU, '/start filep_a2')  # Another film before joining: only the newest message stays
        assert find(newer, 'delete')[0].gone == call.id
        # 10. After joining
        bot.calls.clear()
        await join_req.join_reqs(bot, N(from_user=bot.user(ANU), date=datetime.now()))
        call, = find(bot.calls, 'file')
        assert find(bot.calls, 'delete')[0].gone == find(newer, 'sendPhoto')[0].id
        assert call.file == 'a2' and call.secure and call.text.startswith('<b>✅ Thank you for joining, Anu &lt;3!</b>\nHere is your film.\n\n<b>Sintel</b> (2010)\n1080p · Tamil · 1.3 GB')
        assert words(call) == [['🎞 Other Files', '➕ Save Movie'], ['🎬 Movie Group', '🔥 New OTT Movies']]
        bot.members[CHANNEL].add(BEN)  # Already a member, but never asked to join through the bot
        assert find(await bot.write(BEN, '/start file_a1'), 'file') and await JoinReqs().get_user(BEN)

        # 7. The file, other files, and my list
        call = find(await bot.press(ANU, 'file#a4', photo=None), 'file')[0]
        assert call.text == '<b>Sintel</b> (2010)\n720p · Tamil · 717 MB\n\nEnjoy the film! 🍿' and not call.secure
        call = find(await bot.press(ANU, 'of#a4', photo=False, text=None), 'sendPhoto')[0]
        assert '5 files found' in call.text
        assert 'Dark' in find(await bot.press(ANU, 'of#c1', photo=False, text=None), 'sendMessage')[0].text
        calls = await bot.press(ANU, 'my#a4', photo=False, text=None)
        assert 'Saved' in calls[0].text and button(find(calls, 'editMessageReplyMarkup')[0], '✅ Saved')['style'] == 'success'
        assert button(find(await bot.press(ANU, 'file#a1', photo=None), 'file')[0], '✅ Saved')
        call = find(await bot.write(ANU, '/mylist'), 'sendPhoto')[0]
        assert '1. Sintel' in call.text
        call = find(await bot.press(ANU, button(call, '1')['callback_data']), 'editMessageMedia')[0]
        call = find(await bot.press(ANU, button(call, 'Remove')['callback_data']), 'editMessageMedia')[0]
        assert 'no saved movies yet' in call.text and button(call, '➕ Save Movies')['style'] == 'success'
        # Saving straight from the empty list, and removing again
        call = find(await bot.press(ANU, button(call, '➕ Save Movies')['callback_data']), 'editMessageMedia')[0]
        number = next(x for x in words(call)[0] if f'{x}. Sintel' in call.text)
        calls = await bot.press(ANU, button(call, number)['callback_data'])
        call = find(calls, 'editMessageMedia')[0]
        assert any(c.text == 'Saved' for c in calls) and f'✅ {number}. Sintel' in call.text and button(call, f'✅ {number}')['style'] == 'success'
        assert '1. Sintel' in find(await bot.press(ANU, button(call, '📁 My Saved Movies')['callback_data']), 'editMessageMedia')[0].text
        calls = await bot.press(ANU, button(call, f'✅ {number}')['callback_data'])
        assert any(c.text == 'Removed' for c in calls) and '✅' not in find(calls, 'editMessageMedia')[0].text and not await films.saved(ANU)
        assert 'not here any more' in (await bot.press(ANU, 'sv#gone#0'))[0].text
        # A saved movie with one file comes straight away. The others show their files first.
        single = next(f for f in films.shown() if len(f['files']) == 1 and f['getfile'])
        await films.save(ANU, single['_id'], True)
        await films.save(ANU, sintel['_id'], True)
        call = find(await bot.press(ANU, 'mine#0#'), 'editMessageMedia')[0]
        data = {line.split('. ')[1].split(' (')[0]: button(call, line[0])['callback_data'] for line in re.sub('<.*?>', '', call.text).split('\n') if line[:1].isdigit()}
        assert data['Sintel'].startswith('film#') and data[films.title(single)] == f"file#{single['files'][0]['id']}"
        assert find(await bot.press(ANU, data[films.title(single)]), 'file')[0].file == single['files'][0]['id']
        await films.save(ANU, single['_id'], False)
        await films.save(ANU, sintel['_id'], False)
        assert "can’t be saved" in (await bot.press(ANU, 'my#gone'))[0].text
        await bot.press(ANU, 'my#c1')  # An episode saves its series, which opens with the episodes in order
        dark = next(f for f in films.films.values() if f['series'])
        assert await films.saved(ANU) == [dark['_id']]
        call = next(c for c in await bot.press(ANU, f"film#{dark['_id']}#mine#0#") if getattr(c, 'buttons', None) or c.method.startswith('edit'))
        shown = str(words(call))
        assert 0 < shown.index('S01E01') < shown.index('S01E02')
        await films.save(ANU, dark['_id'], False)

        # Send all
        await bot.write(ANU, 'sintel tamil', GROUP)
        everything_key = f'{GROUP}-{bot.last.id}'
        calls = await bot.press(ANU, f'all#{everything_key}', GROUP)
        assert [c.file for c in find(calls, 'file')] == ['a2', 'a4'] and calls[0].alert
        await JoinReqs().delete_user(ANU)
        calls = await bot.press(ANU, f'all#{everything_key}', GROUP)
        assert calls[0].url.endswith(f'?start=all_{everything_key}') and not find(calls, 'file')
        bot.refuse_links = True  # Then a button takes them there
        assert button(find(await bot.press(ANU, f'all#{everything_key}', GROUP), 'sendMessage')[0], 'Open The Bot')['url'].endswith(everything_key)
        bot.refuse_links = False
        assert find(await bot.write(ANU, f'/start all_{everything_key}'), 'sendPhoto')
        bot.calls.clear()
        await join_req.join_reqs(bot, N(from_user=bot.user(ANU), date=datetime.now()))
        assert len(find(bot.calls, 'file')) == 2
        assert bot_said(await bot.write(BEN, f'/start all_{everything_key}'), chat.OLD) and bot_said(await bot.write(BEN, '/start zzz'), 'not here any more')

        # Alerts
        call = find(await bot.press(ANU, 'al'), 'editMessageMedia')[0]
        assert words(call)[:3] == [['All New Movies'], ['Malayalam', 'Tamil'], ['Hindi', 'Telugu']] and ['Other Languages ▾'] in words(call) and may([call], '✕ Filmy Xy 3')
        assert button(find(await bot.press(ANU, 'al#ta'), 'editMessageMedia')[0], '✅ Tamil')['style'] == 'success'
        others = find(await bot.press(ANU, 'al#more'), 'editMessageMedia')[0]
        assert words(others)[:2] == [['All Other Languages'], ['Korean', 'Chinese']] and words(others)[-1] == ['‹ Back']
        assert button(find(await bot.press(ANU, 'al#ko'), 'editMessageMedia')[0], '✅ Korean')['style'] == 'success'
        assert button(find(await bot.press(ANU, 'al'), 'editMessageMedia')[0], '✅ Other Languages · 1 ▾')['style'] == 'success'
        assert not may(find(await bot.press(ANU, 'al#other'), 'editMessageMedia'), '✅ Korean')
        assert (await films.users.find_one({'_id': ANU}))['alerts'] == ['ta', 'other']
        assert not may(find(await bot.press(ANU, 'al#all'), 'editMessageMedia'), '✅ Tamil')
        assert (await films.users.find_one({'_id': ANU}))['alerts'] == ['all']
        assert not may(find(await bot.press(ANU, button(call, '✕')['callback_data']), 'editMessageMedia'), '✕')
        bot.calls.clear()
        assert await Alerts(films, app_start.alert_sender(bot)).check(time.time() + 9999) == 1
        assert bot.calls[0].chat == ANU and not may(bot.calls, 'Open Movies') and button(bot.calls[0], 'See New Movies')['callback_data'] == 'new#0#'

        # 8. Help and all pages
        call = find(await bot.press(ANU, 'help'), 'editMessageMedia')[0]
        assert words(call) == [['💬 Contact Admin'], ['⚑ Report A Problem'], ['👑 Group Owners', 'ℹ️ About'], ['🏠 Home']]
        assert may(find(await bot.press(BOSS, 'help'), 'editMessageMedia'), 'Admin Tools')
        seen = set()
        async def visit(name):
            seen.add(name)
            for call in find(await bot.press(BOSS, name), 'editMessageMedia'):
                for x in [x for row in call.rows for x in row]:
                    data = x.get('callback_data')
                    if data and data not in seen and data not in ('find', 'rp') and '#' not in data and data != 'al':
                        await visit(data)
        await visit('start')
        assert seen >= {*pages.PAGES, *pages.ADMIN_PAGES, 'help', 'stats', 'rfrsh'} - {'owner_info'}, {*pages.PAGES, *pages.ADMIN_PAGES} - seen
        assert 'Only admins' in (await bot.press(ANU, 'admin'))[0].text
        assert (await bot.press(ANU, 'help', GROUP))[0].url.endswith('?start=help')
        # A problem someone writes
        prompt = find(await bot.press(ANU, 'rp'), 'plain')[0]
        asked = types.Message(id=prompt.id, chat=bot.place(ANU), from_user=types.User(id=1, is_self=True), text=re.sub('<.*?>', '', prompt.text), client=bot)
        calls = await bot.write(ANU, 'The sound is <bad>', reply_to_message=asked)
        assert 'The sound is &lt;bad&gt;' in calls[0].text and 'Thank you' in calls[-1].text

        # Telegram refuses the coloured buttons: the same message with plain ones
        bot.api_works = False
        ui._sent.clear()
        call = find(await bot.write(ANU, '/start'), 'plain photo')[0]
        assert 'Guest: Anu' in call.text and call.rows[0][0].text == '🕵️ Take Your Mysterious Card 🎁' and call.rows[1][0].text == '🔍 Search Movies'
        assert (await bot.write(ANU, 'sintel'))[0].method == 'plain photo' and button(bot.calls[0], '1080p · Tamil').callback_data == 'file#a2'
        bot.api_works = True

        # The app sends files with the same text
        assert await app_start.sender(bot)({'id': ANU}, 'a4') and bot.calls[-1].text.endswith('Enjoy the film! 🍿')
    finally:
        for task in asyncio.all_tasks() - {asyncio.current_task()}:
            task.cancel()
        if ui._state['session']:
            await ui._state['session'].close()
        await server.close()
        await JoinReqs().col.delete_many({})
        await client.drop_database('look_test')


def may(calls, text):
    return any(text in w for c in calls for row in words(c) for w in row) if calls and hasattr(calls[0], 'rows') else False


def bot_said(calls, text):
    return any(text in (c.text or '') for c in calls if hasattr(c, 'text'))


def add(films, title, year):
    film = films.blank(title=title, year=year, keys=[title], state='shown', files=[{'id': title, 'q': '720p', 'langs': ['hi'], 'size': 5, 'name': f'{title} {year} 720p Hindi mkv'}])
    films.films[film['_id']] = film
    return film


def test_emoji():
    """Each message gets one happy emoji, in the background, and trouble with it never touches the answers."""
    async def check():
        bot, seen, reply = Bot(), [], {'ok': True, 'result': True}
        handler, group = buttons.emoji.handlers[0]
        assert group != 0  # Otherwise the message would get no answer
        def written(text='Sintel', chat_id=GROUP, **more):
            made = {'chat': bot.place(chat_id), 'from_user': bot.user(BEN), 'outgoing': False, 'text': types.messages_and_media.message.Str(text) if text else None, **more}
            return types.Message(id=7, client=bot, **made)
        async def gets(*a, **more):
            return bool(await handler.check(bot, written(*a, **more)))
        assert await gets() and await gets(chat_id=BEN) and await gets('/start', BEN) and await gets(None, BEN, voice=N())
        assert not await gets('/settings') and not await gets(None, voice=N()) and not await gets(None, service=enums.MessageServiceType.NEW_CHAT_MEMBERS)
        robot = bot.user(BEN)
        robot.is_bot = True
        assert not await gets(from_user=robot) and await gets(from_user=None) and not await gets(outgoing=True)
        temp.BANNED_USERS.append(BEN)
        assert not await gets()
        temp.BANNED_USERS.remove(BEN)

        async def api(request):
            seen.append((request.match_info['method'], dict(await request.post())))
            return web.json_response(reply)
        site = web.Application()
        site.router.add_post('/bot{token}/{method}', api)
        server = TestServer(site)
        await server.start_server()
        old, ui.API = ui.API, str(server.make_url('')).rstrip('/')
        ui._state.update(session=None, off_until=0)
        try:
            await handler.callback(bot, written())
            await asyncio.sleep(.2)
            method, fields = seen[0]
            assert method == 'setMessageReaction' and fields['chat_id'] == str(GROUP) and fields['message_id'] == '7' and fields['is_big'] == 'true'
            for _ in range(40):
                await react.react(GROUP, 8)
            sent = [json.loads(f['reaction']) for _, f in seen]
            assert all(len(x) == 1 and x[0]['type'] == 'emoji' and x[0]['emoji'] in react.EMOJIS for x in sent)
            assert all(a != b for a, b in zip(sent, sent[1:]))
            # Too many at once: only the emojis wait
            reply.update(ok=False, description='Too Many Requests: retry after 30')
            await react.react(GROUP, 9)
            count = len(seen)
            await react.react(GROUP, 10)
            assert len(seen) == count and ui._state['off_until'] == 0
            react._wait['until'] = 0
            reply.update(description='Bad Request: REACTION_INVALID')
            await react.react(GROUP, 11)
            assert react._wait['until'] == 0
            ui.API = 'http://127.0.0.1:1'  # Telegram cannot be reached
            await react.react(GROUP, 12)
            assert ui._state['off_until'] == 0
        finally:
            await ui._state['session'].close()
            ui.API = old
            ui._state.update(session=None, off_until=0)
            await server.close()
    LOOP.run_until_complete(check())


def test_party():
    """A film file comes with confetti. When Telegram does not want that, the file still comes, once."""
    async def check():
        from struct import pack
        from pyrogram.file_id import FileType
        from database.ia_filterdb import encode_file_id
        from utils import send_all
        bot, seen, reply = Bot(), [], {'ok': True, 'result': {'message_id': 5}}
        async def api(request):
            seen.append((request.match_info['method'], dict(await request.post())))
            return web.json_response(reply)
        site = web.Application()
        site.router.add_post('/bot{token}/{method}', api)
        server = TestServer(site)
        await server.start_server()
        old, ui.API, app, temp.APP = ui.API, str(server.make_url('')).rstrip('/'), temp.APP, None
        ui._state.update(session=None, off_until=0, no_party=False)
        def film(kind=FileType.DOCUMENT, name='Sintel 2010 1080p English mkv', mime='video/x-matroska'):
            return N(file_id=encode_file_id(pack('<iiqq', int(kind), 4, 12345, 67890)), file_name=name, file_size=1024 ** 3, caption=None, mime_type=mime, file_type='document')
        try:
            assert (await chat.send_file(bot, ANU, film(), secure=True)).id == 5
            await chat.send_file(bot, ANU, film(FileType.VIDEO))
            (method, fields), (second, other) = seen
            assert method == 'sendDocument' and second == 'sendVideo' and other['video'] and other['protect_content'] == 'false'
            assert fields['message_effect_id'] == ui.CONFETTI and fields['document'] == film().file_id and fields['protect_content'] == 'true' and fields['chat_id'] == str(ANU)
            assert fields['caption'].startswith('<b>Sintel (2010)') and 'Movie Group' in fields['reply_markup'] and '"style"' in fields['reply_markup']
            assert not bot.calls  # Sent once
            # Several files: one party
            seen.clear()
            await send_all(bot, ANU, [film(), film(), film()], 'file')
            assert len(seen) == 1 and len(find(bot.calls, 'file')) == 2
            # Not a film: no party
            seen.clear(), bot.calls.clear()
            await chat.send_file(bot, ANU, film(name='Sintel 2010 srt', mime='application/x-subrip'))
            assert not seen and len(bot.calls) == 1
            # Telegram refuses this file, then the effect
            reply.update(ok=False, description='Bad Request: wrong file identifier/HTTP URL specified')
            bot.calls.clear()
            await chat.send_file(bot, ANU, film())
            assert len(find(bot.calls, 'file')) == 1 and not ui._state['no_party']
            reply.update(description='Bad Request: EFFECT_ID_INVALID')
            await chat.send_file(bot, ANU, film())
            asked = len(seen)
            await chat.send_file(bot, ANU, film())
            assert ui._state['no_party'] and len(seen) == asked and len(find(bot.calls, 'file')) == 3
            # Blocked: the usual way raises its usual error
            ui._state['no_party'] = False
            reply.update(description='Forbidden: bot was blocked by the user')
            bot.blocked.add(ANU)
            with pytest.raises(PeerIdInvalid):
                await chat.send_file(bot, ANU, film())
        finally:
            await ui._state['session'].close()
            ui.API, temp.APP = old, app
            ui._state.update(session=None, off_until=0, no_party=False)
            await server.close()
    LOOP.run_until_complete(check())


def test_fan_card():
    """A new friend who comes with a shared card raises the level, once. Nothing else does."""
    async def check():
        from database.users_chats_db import db as people
        from plugins import inline
        bot = Bot()
        site = web.Application()
        site.router.add_post('/bot{token}/{method}', bot.api)
        server = TestServer(site)
        await server.start_server()
        old, ui.API = ui.API, str(server.make_url('')).rstrip('/')
        ui._state.update(session=None, off_until=0, no_party=False)
        await asyncio.sleep(.2)  # What the test before this one still writes
        for rows in (chat.db.bot_fans, chat.db.bot_seats, people.col):
            await rows.delete_many({})
        names = {ANU: 'Anu <3', BEN: 'Ben', 44: 'മീര', 45: 'Cara', 46: 'Dev', 47: 'Eli'}
        bot.user = lambda i, name=None: types.User(id=i, first_name=names[i], is_bot=False, is_self=False, client=bot)
        draws, real = [], fans.draw.fan
        async def spy(*a):
            draws.append(a)
            return await real(*a)
        fans.draw.fan = spy
        class Ask:
            def __init__(self, who):
                self.id, self.query, self.from_user, self.plain = 7, fans.SHARES[0], bot.user(who), None
            async def answer(self, **fields):
                self.plain = fields
        try:
            await bot.write(ANU, '/start')
            call, = find(await bot.write(ANU, '/mycard'), 'sendPhoto')
            assert draws[-1] == ('ANU 3', 'M4', 1, 0, 0, 'POPCORN THIEF') and 'You are: Popcorn Thief' in call.text and 'Level 2 has a secret name' in call.text and 'Seat Kicker' not in call.text
            assert words(call) == [['📤 Invite Your Friends'], ['‹ Back']] and button(call, 'Invite')['url'].startswith('https://t.me/share/url?') and 'start%3Dfan_4' in button(call, 'Invite')['url'] and button(call, 'Invite')['style'] == 'success'
            words_sent = parse_qs(urlparse(button(call, 'Invite')['url']).query)['text'][0]
            assert 'MOVIE NIGHT?' in unicodedata.normalize('NFKC', words_sent) and 't.me' not in words_sent and len(button(call, 'Invite')['url']) < 1500
            # Opened again, nothing changed: it is not drawn again. The button on the start page: a new message with confetti, and the start page goes away.
            count = len(draws)
            assert 'YOUR MYSTERIOUS CARD' in find(await bot.press(ANU, 'opencard#'), 'sendPhoto')[0].text  # A closed card from the time when there were closed cards
            assert find(await bot.write(ANU, '/mycard'), 'sendPhoto')[0].picture == 'known' and len(draws) == count
            call, = find(await bot.press(ANU, 'card'), 'sendPhoto')
            assert call.party == ui.CONFETTI and len(find(bot.calls, 'delete')) == 1
            bot.calls.clear()  # Two quick taps are one
            await asyncio.gather(*(fans.surprise(bot, bot.user(ANU), N(id=50, chat=N(id=ANU))) for _ in range(2)))
            assert len(find(bot.calls, 'sendPhoto')) == 1 and [c.gone for c in find(bot.calls, 'delete')] == [50]
            bot.no_effects = True  # Telegram does not want confetti: the card comes without it
            assert not find(await bot.press(ANU, 'card'), 'sendPhoto')[0].party and ui._state['no_party']
            bot.no_effects, ui._state['no_party'] = False, False
            assert call.picture == 'known' and len(draws) == count and words(call)[1:] == [['‹ Back']] and not any(x.startswith('~') for x in ui._sent)
            # Sharing: the picture, and a link that has the seat and not the person's Telegram number
            await inline.answer(bot, Ask(ANU))
            result, = bot.shared
            keys = result['reply_markup']['inline_keyboard']
            assert result['photo_file_id'] == 'known' and 'Anu &lt;3 is a Popcorn Thief!' in result['caption'] and [k[0]['text'] for k in keys] == ['🎟 Get Your Own Card', '🎬 Join Movie Group']
            assert keys[0][0]['url'].endswith('?start=fan_4') and str(ANU) not in json.dumps(result)
            bot.api_works = False
            await inline.answer(bot, ask := Ask(ANU))
            assert ask.plain['results'][0].photo_file_id == 'known'
            bot.api_works = True
            await inline.answer(bot, ask := Ask(BEN))  # No card yet
            assert ask.plain['results'] == [] and ask.plain['switch_pm_parameter'] == 'card'
            # A new friend gets one message, and counts once
            calls = await bot.write(BEN, '/start fan_4')
            call, = find(calls, 'sendPhoto')
            assert 'Welcome, Ben!' in call.text and 'Type a movie or series name' in call.text.split('<blockquote>')[-1] and words(call)[:2] == [['📤 Invite Your Friends'], ['🎬 Join Movie Group']] and draws[-1][:3] == ('BEN', 'M5', 1)
            assert not [c for c in calls if c.chat == ANU]  # Nothing is sent to the friend who shared
            call, = find(await bot.write(BEN, '/start fan_4'), 'sendPhoto')
            assert 'YOUR MYSTERIOUS CARD' in call.text and words(call) == [['📤 Invite Your Friends'], ['🎬 Join Movie Group'], ['‹ Back']] and 'Type a movie or series name' in call.text.split('<blockquote>')[-1]  # A friend's link shows the group
            assert words(find(await bot.write(BEN, '/start card'), 'sendPhoto')[0]) == words(find(await bot.press(BEN, 'card'), 'sendPhoto')[0]) == [['📤 Invite Your Friends'], ['‹ Back']]
            call, = find(await bot.write(ANU, '/start fan_5'), 'sendPhoto')  # Not new: their own card, with the news
            assert 'Ben joined with your card!' in call.text and 'You are: Seat Kicker' in call.text and 'Secret name opened' in call.text and draws[-1][2:5] == (2, 0, 1)
            call, = find(await bot.write(ANU, '/start fan_4'), 'sendPhoto')  # Their own link
            assert 'joined' not in call.text and words(call) == [['📤 Invite Your Friends'], ['‹ Back']] and 'Type a movie' not in call.text and draws[-1][4] == 1
            assert (await fans.fans.find_one({'_id': ANU}))['friends'] == [BEN] and not (await fans.fans.find_one({'_id': BEN})).get('friends')
            await people.col.delete_many({'id': BEN})  # Away and back again: not new
            await bot.write(BEN, '/start fan_4')
            for bad in ('fan_', 'fan_999', 'fan_x', 'fan_²'):
                await people.col.delete_many({'id': 47})
                await fans.fans.delete_many({'_id': 47})
                assert find(await bot.write(47, f'/start {bad}'), 'sendPhoto')
            await asyncio.gather(*(fans.invited(bot.user(i), '4') for i in (44, 45, 46, 46)))
            call, = find(await bot.write(ANU, '/mycard'), 'sendPhoto')
            assert 'and 2 more friends joined' in call.text and 'You are: Cinema Boss' in call.text and 'secret name.' not in call.text and draws[-1][2:5] == (5, 0, 4)
            call, = find(await bot.write(ANU, '/mycard'), 'sendPhoto')
            assert 'boss of the cinema' in call.text and 'joined' not in call.text
            await bot.write(44, '/mycard')
            assert draws[-1][0] == 'MOVIE FAN'  # The font does not have these letters
            # Movies: two files of one film count once
            for i, name in enumerate(('Sintel 2010 1080p English mkv', 'Sintel 2010 720p Tamil mkv', 'Tears of Steel 2012 720p mkv')):
                await chat.send_file(bot, ANU, N(file_id=f'f{i}', file_name=name, file_size=5, caption=None, mime_type='video/x-matroska', file_type='document'))
            await asyncio.sleep(.1)
            await bot.write(ANU, '/mycard')
            assert draws[-1][3] == 2
            bot.api_works = False  # Plain buttons work too
            call, = find(await bot.write(ANU, '/mycard'), 'plain photo')
            assert 'start%3Dfan_4' in button(call, 'Invite').url
            real_send, tries = ui.send, []  # Telegram does not take the long link: the card comes with a short one
            async def refuse(client, chat, text, rows, picture, party):
                tries.append(rows[0][0]['url'])
                if len(tries) == 1:
                    raise BadRequest('BUTTON_URL_INVALID')
                return await real_send(client, chat, text, rows, picture, party=party)
            ui.send = refuse
            try:
                assert find(await bot.write(ANU, '/mycard'), 'plain photo') and len(tries) == 2 and len(tries[1]) < 250
            finally:
                ui.send = real_send
        finally:
            fans.draw.fan = real
            for rows in (chat.db.bot_fans, chat.db.bot_seats, people.col):
                await rows.delete_many({})
            await ui._state['session'].close()
            ui.API = old
            ui._state.update(session=None, off_until=0)
            await server.close()
    LOOP.run_until_complete(check())


def test_colours():
    """Group settings and other messages from Pyrogram get their colours right after they are sent."""
    async def check():
        bot = Bot()
        server = TestServer(app := web.Application())
        app.router.add_post('/bot{token}/{method}', bot.api)
        await server.start_server()
        ui.API, before = str(server.make_url('')).rstrip('/'), ui.API
        ui._state.update(session=None, off_until=0)

        class Plain:
            async def send_message(self, chat_id, text, reply_markup=None):
                return N(id=7, chat=N(id=chat_id))

        class Both(ui.Coloured, Plain):
            pass
        k = types.InlineKeyboardButton
        rows = [[k('Imdb', 'setgs#imdb#True#1'), k('✅ On', 'setgs#imdb#True#1')], [k('Max Buttons', 'setgs#max_btn#True#1'), k('10', 'setgs#max_btn#True#1')],
                [k('ShortLink', 'setgs#is_shortlink#False#1'), k('✕ Off', 'setgs#is_shortlink#False#1')], [k('✕ Close', 'close_data'), k('Site', url='https://a.example')]]
        try:
            assert (await Both().send_message(GROUP, 'x', reply_markup=types.InlineKeyboardMarkup(rows))).id == 7
            assert [[x['style'] for x in row] for row in bot.calls[0].rows] == [['primary', 'success'], ['primary', 'success'], ['primary', 'danger'], ['danger', 'primary']]
            assert bot.calls[0].edits == 7 and len(bot.calls) == 1
            await Both().send_message(GROUP, 'x')
            await Both().send_message(GROUP, 'x', reply_markup=types.ForceReply())
            assert len(bot.calls) == 1
            bot.api_works = False  # Colours fail: the message is still sent
            assert (await Both().send_message(GROUP, 'x', reply_markup=types.InlineKeyboardMarkup(rows))).id == 7
        finally:
            await ui._state['session'].close()
            ui._state['session'], ui.API = None, before
            await server.close()
    LOOP.run_until_complete(check())


def test_pictures_are_remembered():
    """After a restart, a picture that was uploaded before is not uploaded again, unless it changed."""
    async def check():
        bot = Bot()
        server = TestServer(app := web.Application())
        app.router.add_post('/bot{token}/getMe', lambda request: web.json_response({'ok': True, 'result': {}}))
        app.router.add_post('/bot{token}/{method}', bot.api)
        await server.start_server()
        ui.API, before = str(server.make_url('')).rstrip('/'), ui.API
        shelf = chat.db.test_pictures
        await shelf.delete_many({})

        async def restart():
            for task in list(ui._later):
                task.cancel()
            if ui._state['session']:
                await ui._state['session'].close()
            ui._sent.clear()
            ui._state.update(session=None, off_until=0)
            await ui.begin(shelf)
            bot.calls.clear()
        try:
            await restart()
            await ui.send(bot, ANU, 'x', [], 'welcome')
            await asyncio.sleep(.2)
            assert isinstance(bot.calls[0].picture, bytes) and await shelf.count_documents({}) == 1
            await restart()
            await ui.send(bot, ANU, 'x', [], 'welcome')
            assert bot.calls[0].picture == 'known'

            class Real:  # Telegram does not answer, so Pyrogram sends. It cannot read the remembered id, it needs the picture.
                got = []

                async def send_photo(self, photo, **more):
                    self.got.append(photo.read())
                    return N(id=8, photo=None)

                async def edit_message_media(self, chat_id, message_id, media, reply_markup=None):
                    self.got.append(media.media.read())
            ui._state['off_until'] = time.time() + 60
            assert 'welcome' in ui._sent and (await ui.send(Real(), ANU, 'x', [], 'welcome')).id == 8
            await ui.edit(Real(), N(id=8, chat=N(id=ANU), photo=True, text=None), 'x', [], 'welcome')
            assert len(Real.got) == 2 and all(Real.got)
            ui._state['off_until'] = 0
            await shelf.update_many({}, {'$set': {'version': 1}})  # The pictures changed
            await restart()
            await ui.send(bot, ANU, 'x', [], 'welcome')
            assert isinstance(bot.calls[0].picture, bytes)
        finally:
            for task in list(ui._later):
                task.cancel()
            await shelf.drop()
            await ui._state['session'].close()
            ui._sent.clear()
            ui._state.update(session=None, store=None)
            ui.API = before
            await server.close()
    LOOP.run_until_complete(check())


def test_menu():
    """The menu and profile are set at the start. Texts and the picture only when they changed, so changes in BotFather are kept."""
    from look import menu
    assert len(menu.DESCRIPTION.encode('utf-16-le')) <= 1024 and 'START' in __import__('unicodedata').normalize('NFKC', menu.DESCRIPTION) and len(menu.ABOUT.encode('utf-16-le')) <= 240

    async def check():
        calls, broken = [], set()

        async def api(request):
            form, method = dict(await request.post()), request.match_info['method']
            if 'file' in form:
                form['file'] = form['file'].file.read()
            calls.append((method, {k: v if not isinstance(v, str) or v[:1] not in '{[' else json.loads(v) for k, v in form.items()}))
            return web.json_response({'ok': False, 'description': 'no'} if method in broken else {'ok': True, 'result': True})
        server = TestServer(app := web.Application())
        app.router.add_post('/bot{token}/{method}', api)
        await server.start_server()
        ui.API, before = str(server.make_url('')).rstrip('/'), ui.API
        ui._state.update(session=None, off_until=0)
        shelf, was = chat.db.test_settings, temp.APP
        await shelf.delete_many({})
        temp.APP = True
        try:
            broken.add('setMyProfilePhoto')
            await menu.set_up(shelf)
            lists = {json.dumps(x['scope']): [c['command'] for c in x['commands']] for m, x in calls if m == 'setMyCommands'}
            assert lists[json.dumps({'type': 'all_private_chats'})] == ['start', 'mylist', 'mycard', 'search', 'status']
            assert lists[json.dumps({'type': 'all_group_chats'})] == ['start', 'search']
            assert lists[json.dumps({'type': 'chat', 'chat_id': BOSS})] == ['start', 'website', 'mylist', 'mycard', 'search', 'status']
            buttons = {x.get('chat_id'): x['menu_button']['type'] for m, x in calls if m == 'setChatMenuButton'}
            assert buttons[None] == buttons[str(BOSS)] == 'commands'
            photo = next(x for m, x in calls if m == 'setMyProfilePhoto')
            assert photo['photo'] == {'type': 'static', 'photo': 'attach://file'} and photo['file'] == menu.PICTURE.read_bytes()
            for again in (['setMyProfilePhoto'], []):  # What failed is tried again, the rest is not
                calls.clear()
                broken.clear()
                await menu.set_up(shelf)
                assert [m for m, _ in calls if m not in ('setMyCommands', 'setChatMenuButton')] == again
        finally:
            temp.APP = was
            await shelf.drop()
            await ui._state['session'].close()
            ui._state.update(session=None)
            ui.API = before
            await server.close()
    LOOP.run_until_complete(check())


def test_strong():
    """Every message is bold, and links, quotes and commands inside it still work."""
    from pyrogram.parser import Parser
    assert ui.strong('<b>Hi 👋</b>\nWrite a <a href="x">name</a> &lt;3') == '<b>Hi 👋\nWrite a </b><a href="x"><b>name</b></a> <b>&lt;3</b>'
    assert ui.strong('Use <code>/link</code> now') == '<b>Use</b> <code>/link</code> <b>now</b>' and ui.strong('') == ''
    assert ui.bold('<b>Hi A1 &lt;3</b> @some_name /help') == '<b>𝗛𝗶 𝗔𝟭 &lt;𝟯</b> @some_name /help'
    parser = Parser(None)
    ui.write_strong(parser)

    async def check(text, mode=enums.ParseMode.HTML):
        found = await parser.parse(text, mode)
        return found['message'], [(type(x).__name__[13:], x.offset, x.length) for x in found['entities'] or []]
    run = LOOP.run_until_complete
    assert run(check('🎬 <b>Hi</b> there')) == ('🎬 Hi there', [('Bold', 0, 11)])
    assert run(check('Use <code>/a</code> now')) == ('Use /a now', [('Bold', 0, 4), ('Code', 4, 2), ('Bold', 6, 4)])
    assert run(check('plain', enums.ParseMode.DISABLED)) == ('plain', [('Bold', 0, 5)]) and run(check('')) == ('', [])
