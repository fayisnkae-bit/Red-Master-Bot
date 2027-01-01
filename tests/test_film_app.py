"""Run: MONGO_TEST_URI=mongodb://127.0.0.1:27017 python -m pytest tests   (uses and drops its own test database)"""
import asyncio
import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from motor.motor_asyncio import AsyncIOMotorClient
from webapp.films import Films, Problem, youtube_id
from webapp.parse import parse
from webapp.routes import add_app, telegram_user
from webapp.tmdb import TMDB

TOKEN = '1:test'
URI = os.environ.get('MONGO_TEST_URI')
needs_db = pytest.mark.skipif(not URI, reason='MONGO_TEST_URI is not set')


def signed(user_id=5, token=TOKEN, age=0, **more):
    data = {'auth_date': str(int(time.time()) - age), 'query_id': 'q', 'user': json.dumps({'id': user_id, 'first_name': 'A', **more})}
    text = '\n'.join(f'{k}={v}' for k, v in sorted(data.items()))
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    return urlencode({**data, 'hash': hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()})


@pytest.mark.parametrize('name,title,year,quality,langs,clear', [
    ('Highland Road 2027 Malayalam 1080p WEB DL x264 mkv', 'Highland Road', 2027, '1080p', ['ml'], True),
    ('Highland.Road.(2027).Mal.720p.mkv', 'Highland Road', 2027, '720p', ['ml'], True),
    ('@Some_channel Tears_of_Steel 2012 480p', 'Tears of Steel', 2012, '480p', [], True),
    ('[ABC] City of Smoke 2027 Telugu + Hindi 720p HEVC mkv', 'City of Smoke', 2027, '720p', ['te', 'hi'], True),
    ('2018 2023 Malayalam 1080p mkv', '2018', 2023, '1080p', ['ml'], True),
    ('1917 2019 English 720p', '1917', 2019, '720p', ['en'], True),
    ('Blade Runner 2049 2017 4K', 'Blade Runner 2049', 2017, '2160p', [], True),
    ('The English Teacher 2013 480p', 'The English Teacher', 2013, '480p', [], True),
    ('Golden Sand Hindi 720p', 'Golden Sand', None, '720p', ['hi'], True),
    ('Leo 2023 [Tamil + Telugu + Hindi] 1080p mkv', 'Leo', 2023, '1080p', ['ta', 'te', 'hi'], True),
    ('[Tamil Films] Leo 2023 Malayalam 720p', 'Leo', 2023, '720p', ['ml'], True),
    ('Leo (Tamil) (2023) 720p', 'Leo', 2023, '720p', ['ta'], True),
    ('Leo Tamil & Hindi 2023 720p', 'Leo', 2023, '720p', ['ta', 'hi'], True),
    ('Leo Hindi Dubbed 720p', 'Leo', None, '720p', ['hi'], True),
    ('Leo English Dubbed 2023 480p', 'Leo', 2023, '480p', ['en'], True),
    ('Leo 2023 Tamil 720p ESub', 'Leo', 2023, '720p', ['ta'], True),
    ('Leo 2023 720p Tamil ESubs', 'Leo', 2023, '720p', ['ta'], True),
    ('Leo 2023 Malayalam 720p English Subtitles', 'Leo', 2023, '720p', ['ml'], True),
    ('Johnny English 2003 Hindi 720p', 'Johnny English', 2003, '720p', ['hi'], True),
    ('Big Ben 720p', 'Big Ben', None, '720p', [], True),
    ('Love & 2023 720p', 'Love &', 2023, '720p', [], True),
    ('VID 20261226 WA0001 mp4', 'VID 20261226 WA0001', None, '', [], False),
    ('Dark S01E02 720p mkv', 'Dark', None, '720p', [], False),
    ('', '', None, '', [], False),
])
def test_names(name, title, year, quality, langs, clear):
    got = parse(name)
    assert (got['title'], got['year'], got['quality'], got['langs'], got['clear']) == (title, year, quality, langs, clear)


def test_channel_tag_and_old_film():
    name, caption = '@CC Links The Kid 1921 1080p BluRay x264 YIFY mp4', '@CC_Links.The.Kid.1921.1080p.BluRay.x264.YIFY.mp4'
    got = parse(name, caption)
    assert (got['title'], got['year'], got['quality'], got['clear']) == ('The Kid', 1921, '1080p', True)
    assert parse('Highland Road 2027 720p', None)['title'] == 'Highland Road'
    assert parse('Highland Road 2027 720p', 'Join @High and @Road_x')['title'] == 'Highland Road'


@pytest.mark.parametrize('name,title,season,first,last', [
    ('Night Road S01E02 720p mkv', 'Night Road', 1, 2, None),
    ('[S01 E03] Night Road [720p] [Dual Audio] mkv', 'Night Road', 1, 3, None),
    ('Night Road [S02E01] 720p', 'Night Road', 2, 1, None),
    ('Night Road S01 EP01 06 720p', 'Night Road', 1, 1, 6),
    ('Night Road S01E01 E06 720p', 'Night Road', 1, 1, 6),
    ('Night Road S01E01 10 bit 720p', 'Night Road', 1, 1, None),
    ('Night Road Season 2 Episode 3', 'Night Road', 2, 3, None),
    ('Night Road Ep 173', 'Night Road', 1, 173, None),
    ('Night Road S02 Tamil 720p', 'Night Road', 2, None, None),
])
def test_episodes(name, title, season, first, last):
    got = parse(name)
    assert (got['title'], got['season'], got['episode'], got['last'], got['named'], got['clear']) == (title, season, first, last, True, False)


def test_missing_names():
    # The caption's tag runs on into the film's name, so nobody can say where the name starts.
    name, caption = '@Some Films Night Road 2024 1080p Tamil Telugu mkv', '@Some_Films_Night_Road_2024_1080p_Tamil___Telugu___mkv'
    got = parse(name, caption)
    assert 'Night Road' in got['title'] and not got['named'] and not got['clear']
    assert not parse('mkv')['named'] and not parse('[Some] [1080p] Telugu mkv')['named'] and parse('Tamil 2024 720p')['named']
    assert parse('Night Road 2024 720p', 'From @Some_720p_films')['clear']


@needs_db
def test_series():
    async def work():
        tv = {**raw_film(1, '', 2020), 'name': 'Night Road', 'first_air_date': '2020-01-01'}
        async with World(FakeTMDB([raw_film(1, 'Highland Road', 2027)], series=[tv]), auto=True) as w:
            await w.add('m', 'Highland Road 2027 720p mkv')
            for i, name in enumerate(['Night Road S02E01 720p mkv', 'night.road.2021.S01E10.720p.mkv', 'Night Road S01E02 1080p Tamil mkv',
                                      'Night Road S01E02 480p Tamil mkv', 'Night Road S01 720p mkv']):
                await w.add(f's{i}', name)
            await w.films.sync()
            await w.films.look_up()                # film 1 and series 1 are two different things on TMDB
            # Other people can't see, open, save or get it until an admin shows it to everyone.
            secret = (await w.ask('home', user=1))['series'][0]['id']
            file = (await w.ask('film', {'id': secret}, user=1))['files'][0]['id']
            async def closed():
                home = await w.ask('home')
                assert not home['series'] and 'Night' not in str(home) and 'Night' not in str(await w.ask('search', {'q': 'night road'}))
                assert not (await w.ask('search'))['series'] and 'Night' not in str(await w.ask('trailers'))
                for path, more in (('film', {}), ('get', {'file': file}), ('save', {'on': True})):
                    await w.ask(path, {'id': secret, **more}, status=400)
                assert not w.sent and not any(f['series'] for f in w.films.shown())
            await closed()
            await w.ask('admin/public', {'id': secret, 'on': True}, status=403)
            await closed()
            await w.ask('admin/public', {'id': secret, 'on': True}, user=1)
            home = await w.ask('home')
            card, = home['series']
            assert (card['title'], card['series'], card['poster']) == ('Night Road', 2, '/p.jpg')
            assert [f['title'] for f in home['week']] == ['Highland Road'] and 'series' not in home['week'][0]
            page = await w.ask('film', {'id': card['id']})
            assert [(f['s'], f['e'], f['q']) for f in page['files']] == [(1, None, '720p'), (1, 2, '480p'), (1, 2, '1080p'), (1, 10, '720p'), (2, 1, '720p')]
            assert (await w.ask('get', {'id': card['id'], 'file': page['files'][3]['id']}))['sent'] and w.sent == [(5, 's1')]
            only = await w.ask('search', {'genre': -1})
            assert [f['title'] for f in only['films']] == ['Night Road'] and only['series']
            await w.add('s9', 'Night Road S03E01 720p mkv')
            await w.films.sync()
            assert (await w.ask('home'))['series'][0]['series'] == 3
            await w.ask('admin/public', {'id': secret, 'on': False}, user=1)
            assert not (await w.ask('home'))['series']
            await w.films.edit({'id': card['id'], 'title': 'Night Roads', 'show': True, 'getfile': True})
            await w.add('s10', 'Night Roads S03E02 720p mkv')
            await w.films.sync()
            assert len(w.films.films) == 2
    run(work)


@needs_db
def test_mixed_names_come_apart():
    """Films an older reader mixed under "mkv", and episodes it kept one by one."""
    async def work():
        async with World(auto=True) as w:
            wrong = '@Some Films Night Road 2024 1080p Tamil mkv', '@Some_Films_Night_Road_2024_1080p___Tamil_mkv'
            names = {'a': ('[S01 E01] We Are Here [720p] mkv', ''), 'b': ('Rain Road 2026 720p mkv', ''), 'p': ('Public Road 2026 720p mkv', ''), 'q': ('Public Road 2026 480p mkv', ''), 'c': wrong, 'd': ('Dark Hill S01E01 720p mkv', ''),
                     'e': ('Dark Hill S01E02 720p mkv', ''), 'h': ('Hidden S01E01 720p mkv', ''), 'k': ('Secret Hill 2020 720p mkv', '')}
            for i, (name, caption) in names.items():
                await w.db.andi.insert_one({'_id': i, 'file_name': name, 'caption': caption, 'file_size': 1, 'mime_type': 'video/mp4', 'file_type': 'document'})
            file = lambda i: {'id': i, 'q': '720p', 'langs': [], 'size': 1, 'name': names[i][0]}
            old = [dict(title='mkv', keys=['mkv:'], files=[file('a'), file('b'), file('c'), file('p')], state='shown'), dict(title='Public Road', year=2026, keys=['publicroad:2026'], files=[file('q')], state='shown'), dict(title='Dark Hill', keys=['file:1'], files=[file('d')], state='check'),
                   dict(title='Dark Hill', keys=['file:2'], files=[file('e')], state='check'), dict(title='x', keys=['x:'], files=[file('h'), file('k')], state='hidden')]
            for o in old:
                await w.db.app_films.insert_one(Films.blank(**o))
            await w.films.load()
            first = next(f['_id'] for f in w.films.films.values() if f['title'] == 'mkv')
            await w.films.save(5, first, True)
            for turn in range(2):
                if turn:                                   # after a restart, everything is the same
                    await w.films.load()
                    w.films.auto, w.films.counts = True, None
                await w.films.sync()
                got = sorted((f['title'], f['state'], sorted(x['id'] for x in f['files'])) for f in w.films.films.values())
                assert got == [('Dark Hill', 'shown', ['d', 'e']), (parse(*wrong)['title'], 'check', ['c']), ('Public Road', 'shown', ['p']), ('Public Road', 'shown', ['q']), ('Rain Road', 'shown', ['b']),
                               ('We Are Here', 'shown', ['a']), ('x', 'hidden', ['h', 'k'])], got
                assert await w.db.app_films.count_documents({}) == 7
            assert [[x['id'] for x in f['files']] for f in w.films.shown()] == [['q']]     # other people see only what was right before
            assert all(f['told'] for f in w.films.shown(True) if f['only_admins'])         # nobody gets a message about files that were here before
            assert not (await w.ask('mine'))['films']
            await w.films.save(1, next(f['_id'] for f in w.films.films.values() if f['title'] == 'We Are Here'), True)
            kept = (await w.ask('mine', user=1))['films']
            assert len(kept) == 1
    run(work)


@needs_db
def test_names_are_read_again():
    async def work():
        async with World() as w:
            await w.db.andi.insert_one({'_id': 'k', 'file_name': '@CC Links The Kid 1921 1080p mp4', 'caption': '@CC_Links.The.Kid.1921', 'file_size': 1, 'mime_type': 'video/mp4', 'file_type': 'document'})
            old = {'title': 'Links The Kid 1921', 'keys': ['linksthekid1921:'], 'files': [{'id': 'k', 'q': '1080p', 'langs': [], 'size': 1, 'name': 'x'}]}
            await w.db.app_films.insert_one(Films.blank(**old, state='shown'))
            await w.films.load()
            await w.films.sync()
            film, = w.films.films.values()
            assert (film['title'], film['year'], film['keys'], film['state']) == ('The Kid', 1921, ['thekid:1921'], 'shown')
            assert (await w.db.app_settings.find_one({'_id': 'app'}))['reader'] == w.films.reader
            assert (await w.db.app_films.find_one({}))['title'] == 'The Kid'
    run(work)


def test_signature():
    assert telegram_user(signed(), TOKEN)['id'] == 5
    assert telegram_user(signed(token='2:other'), TOKEN) is None
    assert telegram_user(signed(age=90000), TOKEN) is None
    assert telegram_user(signed().replace('first_name', 'last_name'), TOKEN) is None
    for bad in ('', 'x', 'hash=1', 'user=%7B%7D&auth_date=1&hash=é', signed() + '&user=1'):
        assert telegram_user(bad, TOKEN) is None


def test_youtube():
    for link in ('https://youtu.be/abcdefghijk?t=3', 'https://www.youtube.com/watch?app=x&v=abcdefghijk', 'https://youtube.com/shorts/abcdefghijk', 'abcdefghijk'):
        assert youtube_id(link) == 'abcdefghijk'
    for link in ('https://evil.com/?v=1', 'javascript:alert(1)', 'https://youtu.be/abcdefghijklm'):
        with pytest.raises(Problem):
            youtube_id(link)


def raw_film(film_id, title, year, lang='ml', trailer='abcdefghijk'):
    return {'id': film_id, 'title': title, 'release_date': f'{year}-01-15', 'original_language': lang, 'overview': 'Story',
            'poster_path': '/p.jpg', 'backdrop_path': '/b.jpg', 'genres': [{'id': 53}], 'runtime': 120, 'vote_average': 7.44, 'vote_count': 9,
            'translations': {'translations': [{'iso_639_1': 'ml', 'data': {'overview': 'കഥ'}}, {'iso_639_1': 'hi', 'data': {'overview': ''}}]},
            'videos': {'results': [{'site': 'YouTube', 'type': 'Teaser', 'key': 'teasertease'}, {'site': 'Vimeo', 'type': 'Trailer', 'key': 'x'},
                                   {'site': 'YouTube', 'type': 'Trailer', 'key': trailer, 'official': True}]},
            'credits': {'cast': [{'name': 'Someone'}]}, 'images': {'backdrops': [{'file_path': '/b.jpg'}, {'file_path': '/s.jpg'}]},
            'release_dates': {'results': [{'iso_3166_1': 'IN', 'release_dates': [{'type': 3, 'release_date': '2099-01-15T00:00:00.000Z'},
                                                                                {'type': 4, 'release_date': '2099-02-19T00:00:00.000Z'}]}]}}


class FakeTMDB(TMDB):
    def __init__(self, films=(), broken=False, series=()):
        super().__init__('key')
        self.raw, self.broken, self.series = {f['id']: f for f in films}, broken, {f['id']: f for f in series}

    async def get(self, path, **params):
        if self.broken:
            raise RuntimeError('TMDB answered 500')
        if '/tv' in path:
            return {'results': list(self.series.values())} if path == '/search/tv' else self.series.get(int(path.split('/')[-1]))
        if path == '/search/movie':
            words = params['query'].lower().split()[0]
            return {'results': [f for f in self.raw.values() if words in f['title'].lower() and ('year' not in params or f['release_date'][:4] == params['year'])]}
        return self.raw.get(int(path.split('/')[-1]))


class World:
    """An app with two empty file databases, like the bot's."""
    def __init__(self, tmdb=None, everyone=True, auto=False):
        self.client = AsyncIOMotorClient(URI)
        self.name = f'film_app_test_{os.getpid()}_{time.time_ns()}'
        self.db, self.tmdb, self.everyone = self.client[self.name], tmdb, everyone
        self.auto = auto
        self.sent, self.can_send, self.banned = [], True, []

    async def __aenter__(self):
        self.films = Films(self.db, [self.db.andi, self.db.andi2], self.tmdb)
        await self.films.load()
        assert self.films.auto is True
        self.films.auto = self.auto

        async def send(user, file_id):
            self.sent.append((user['id'], file_id))
            return self.can_send

        async def report(user, kind, text):
            self.reports.append((user['id'], kind, text))
            return self.can_send
        self.reports = []
        app = web.Application()
        add_app(app, self.films, bot_token=TOKEN, bot_name=lambda: 'Test_bot', admins=[1, 'boss'], everyone=self.everyone,
                banned=lambda: self.banned, send=send, report=report, contact='https://t.me/someone')
        self.http = TestClient(TestServer(app))
        await self.http.start_server()
        return self

    async def __aexit__(self, *error):
        await self.http.close()
        await self.client.drop_database(self.name)
        self.client.close()

    async def add(self, file_id, name, size=1000, col='andi', mime='video/x-matroska', kind='document'):
        await self.db[col].insert_one({'_id': file_id, 'file_name': name, 'file_size': size, 'mime_type': mime, 'file_type': kind})

    async def ask(self, path, data=None, user=5, status=200, **more):
        r = await self.http.post('/app/api/' + path, json=data or {}, headers={'X-Telegram-Data': signed(user, **more)})
        body = await r.json()
        assert r.status == status, (path, r.status, body)
        return body


def run(work):
    asyncio.run(work())


@needs_db
def test_files_become_films():
    async def work():
        async with World() as w:
            await w.add('a', 'Highland Road 2027 Malayalam 1080p mkv', 900)
            await w.add('b', 'Highland Road (2027) Malayalam 480p mkv', 200, col='andi2')
            await w.add('c', 'VID 2034 mp4')
            await w.add('d', 'A song.mp3', mime='audio/mpeg', kind='audio')
            await w.films.sync()
            rows = (await w.ask('admin/list', user=1))
            assert rows['counts'] == {'shown': 0, 'waiting': 1, 'check': 1, 'hidden': 0}
            assert (await w.ask('home'))['hero'] is None and (await w.ask('search', {'q': 'highland'}))['films'] == []
            film = next(f for f in rows['films'] if f['state'] == 'waiting')
            await w.ask('film', {'id': film['id']}, status=400)          # not approved yet
            await w.ask('admin/state', {'id': film['id'], 'state': 'shown'}, user=1)
            home = await w.ask('home')
            assert home['hero']['id'] == film['id'] and len(home['week']) == 1 and home['admin'] is False
            page = await w.ask('film', {'id': film['id'], 'lang': 'ml'})
            assert [f['q'] for f in page['files']] == ['480p', '1080p']
            assert 'name' not in page['files'][0]
            # A later file joins the approved film. A removed file leaves it.
            await w.add('e', 'highland road 2027 malayalam 720p mkv', 500)
            await w.db.andi.delete_one({'_id': 'a'})
            await w.films.sync()
            assert [f['q'] for f in (await w.ask('film', {'id': film['id']}))['files']] == ['480p', '720p']
            # All of it is still there after a restart.
            again = Films(w.db, w.films.sources)
            await again.load()
            assert again.films == w.films.films
            await w.db.andi.delete_many({})
            await w.db.andi2.delete_many({})
            await w.films.sync()
            assert (await w.ask('home'))['hero'] is None and list(w.films.films) == [film['id']]
    run(work)


@needs_db
def test_get_file():
    async def work():
        async with World() as w:
            await w.add('file-one', 'Highland Road 2027 Malayalam 720p mkv')
            await w.films.sync()
            film = next(iter(w.films.films.values()))
            await w.films.set_state(film['_id'], 'shown')
            file = (await w.ask('film', {'id': film['_id']}))['files'][0]['id']
            ask = {'id': film['_id'], 'file': file}
            assert await w.ask('get', ask) == {'sent': True, 'chat': 'https://t.me/Test_bot'}
            assert w.sent == [(5, 'file-one')]
            w.can_send = False
            assert (await w.ask('get', ask))['chat'] == 'https://t.me/Test_bot?start=file_file-one'
            await w.ask('get', {**ask, 'file': 'file-one'}, status=400)
            for _ in range(18):
                await w.ask('get', ask)
            assert await w.ask('get', ask) == {'slow': True}
            await w.films.edit({'id': film['_id'], 'title': 'Highland Road', 'year': 2027, 'show': True, 'getfile': False})
            assert (await w.ask('film', {'id': film['_id']}))['files'] == []
            await w.ask('get', ask, user=6, status=400)
            await w.films.edit({'id': film['_id'], 'title': 'Highland Road', 'year': 2027, 'show': False, 'getfile': True})
            await w.ask('get', ask, user=6, status=400)
    run(work)


@needs_db
def test_who_can_ask():
    async def work():
        async with World() as w:
            r = await w.http.post('/app/api/home', json={})
            assert r.status == 401
            for path in ('admin/list', 'admin/options', 'admin/save', 'admin/state', 'admin/remove', 'admin/auto'):
                await w.ask(path, {'title': 'X', 'show': True}, status=403)
            assert not w.films.films and not w.films.auto
            assert (await w.ask('home', username='BOSS'))['admin'] is True
            assert (await w.ask('home', user=1))['admin'] is True
            w.banned.append(5)
            await w.ask('home', status=403)
            bad = await w.http.post('/app/api/home', data='[1]', headers={'X-Telegram-Data': signed(6)})
            assert bad.status == 400
            for data in ({'id': {'$ne': ''}}, {'id': None}, {'id': ['a']}):
                await w.ask('film', data, user=6, status=400)
                await w.ask('save', {**data, 'on': True}, user=6, status=400)
        async with World(everyone=False) as w:
            await w.ask('home', status=403)
            await w.ask('home', user=1)
    run(work)


@needs_db
def test_details_and_auto():
    async def work():
        tmdb = FakeTMDB([raw_film(1, 'Highland Road', 2027), raw_film(2, 'Rain', 2020), raw_film(3, 'Rain', 2021)])
        async with World(tmdb) as w:
            await w.add('a', 'Highland Road 2027 720p mkv')
            await w.add('b', 'Highland Roads 2027 480p mkv')   # another spelling
            await w.add('c', 'Rain 720p mkv')                  # two films have this name
            await w.add('d', 'Unknown Thing 2025 720p mkv')
            await w.films.sync()
            await w.films.look_up()
            rows = await w.ask('admin/list', user=1)
            assert rows['counts'] == {'shown': 0, 'waiting': 1, 'check': 2, 'hidden': 0}
            film = (await w.ask('admin/list', {'state': 'waiting'}, user=1))['films'][0]
            assert len(film['files']) == 2 and film['trailer'] == 'abcdefghijk' and film['rating'] == 7.4
            assert (await w.ask('trailers'))['films'] == []          # it is not shown yet
            await w.ask('admin/state', {'id': film['id'], 'state': 'shown'}, user=1)
            assert [f['id'] for f in (await w.ask('trailers'))['films']] == [film['id']]
            page = await w.ask('film', {'id': film['id'], 'lang': 'ml'})
            assert page['story'] == 'കഥ' and page['scenes'] == ['/s.jpg'] and page['cinema'] == '2099-01-15'
            assert (await w.ask('film', {'id': film['id'], 'lang': 'hi'}))['story'] == 'Story'
            home = await w.ask('home')
            assert len(home['ott']) == len(home['cinema']) == 1
            assert [f['id'] for f in (await w.ask('search', {'q': 'hyland rod'}))['films']] == [film['id']]
            assert (await w.ask('search', {'q': 'hyland rod'}))['close'] is True
            assert (await w.ask('search', {'q': 'zzqx'}))['films'] == []
            assert (await w.ask('search', {'genre': 53, 'lang': 'ml'}))['films'] and not (await w.ask('search', {'genre': 18}))['films']
            # The admin picks the right "Rain".
            rain = next(f for f in (await w.ask('admin/list', {'state': 'check'}, user=1))['films'] if f['title'] == 'Rain')
            assert len((await w.ask('admin/options', {'title': 'Rain'}, user=1))['films']) == 2
            done = await w.ask('admin/save', {'id': rain['id'], 'title': 'Rain', 'year': '2021', 'tmdb': 3, 'show': True, 'getfile': True}, user=1)
            assert done['tmdb'] == 3 and done['state'] == 'shown'
            # Automatic mode also shows films that TMDB does not know.
            await w.ask('admin/auto', {'on': True}, user=1)
            tmdb.raw[4] = raw_film(4, 'Night Bus', 2026)
            await w.add('e', 'Night Bus 2026 720p mkv')
            await w.add('f', 'Not A Film 2026 720p mkv')
            await w.films.sync()
            await w.films.look_up()
            assert {f['title']: f['state'] for f in w.films.films.values() if f['year'] == 2026} == {'Night Bus': 'shown', 'Not A Film': 'shown'}
        async with World(FakeTMDB(broken=True)) as w:
            await w.add('a', 'Highland Road 2027 720p mkv')
            await w.films.sync()
            await w.films.look_up()
            assert next(iter(w.films.films.values()))['looked'] is False   # asked again next time
    run(work)


@needs_db
def test_dubbed_files():
    async def work():
        async with World(auto=True) as w:
            for i, name in enumerate(('Leo 2023 1080p mkv', 'Leo 2023 Hindi Dubbed 720p mkv', 'Leo Malayalam 2023 480p mkv', 'Leo 2023 [Tamil + Telugu] 720p mkv')):
                await w.add(f'l{i}', name)
            await w.films.sync()
            film, = w.films.films.values()
            await w.films._put(film, lang='en')                          # the original language
            page = await w.ask('film', {'id': film['_id'], 'lang': 'en'})
            assert page['langs'][0] == 'en' and set(page['langs']) == {'en', 'hi', 'ml', 'ta', 'te'}
            assert sorted(f['langs'] for f in page['files']) == [['en'], ['hi'], ['ml'], ['ta', 'te']]
            assert len((await w.ask('search', {'lang': 'hi'}))['films']) == 1
            for f in film['files']:                                       # as an older reader stored them
                f['langs'] = []
            w.films.reader, w.films.counts = 2, None                      # and the bot restarted
            await w.films.sync()
            assert [f['langs'] for f in film['files']] == [[], ['hi'], ['ml'], ['ta', 'te']]
    run(work)


def test_puzzle_words():
    from webapp.play import scramble, week_of
    from datetime import date
    assert sorted(scramble('The Kid')) == sorted('THE KID') and scramble('The Kid') != 'THE KID'
    assert scramble('മായ') in ('മായ', 'യമാ') and scramble('A') == 'A'
    assert week_of(date(2026, 12, 26)) == '2026-12-20' and week_of(date(2026, 12, 27)) == '2026-12-27'


@needs_db
def test_puzzle(monkeypatch):
    async def work():
        from datetime import datetime
        from webapp.play import Play, ZONE
        clock = [ZONE.localize(datetime(2026, 12, 23, 19, 59))]
        monkeypatch.setattr(Play, 'now', lambda self: clock[0])
        async with World(auto=True) as w:
            await w.add('a', 'Film A 2026 720p mkv')
            await w.films.sync()
            assert (await w.ask('puzzle'))['ready'] is False
            assert (await w.ask('trailers'))['films'] == []          # no trailer yet
            for n in 'BCDEF':
                await w.add(n, f'Film {n} 2026 720p mkv')
            await w.films.sync()
            p = await w.ask('puzzle')
            assert len({o['id'] for o in p['options']}) == 4 and p['kind'] == 'letters' and p['answer'] == ''
            assert not {'film', 'title', 'right'} & set(p)                       # the answer stays secret
            right = (await w.db.app_settings.find_one({'_id': 'puzzle'}))['film']
            wrong = next(o['id'] for o in p['options'] if o['id'] != right)
            await w.ask('puzzle/answer', {'day': p['day'], 'choice': 'x'}, status=400)
            await w.ask('puzzle/answer', {'day': '2026-01-01', 'choice': right}, status=400)
            a = await w.ask('puzzle/answer', {'day': p['day'], 'choice': wrong})
            assert a['right'] is False and a['film'] == right and a['board'] == []
            assert (await w.ask('puzzle/answer', {'day': p['day'], 'choice': right}))['right'] is False    # one try a day
            b = await w.ask('puzzle/answer', {'day': p['day'], 'choice': right}, user=6)
            assert b['right'] and [(x['points'], x['me'], x['badge']) for x in b['board']] == [(10, True, False)]
            await w.films.set_state(right, 'hidden')                              # people played it, so it stays today
            assert (await w.ask('puzzle', user=6))['open'] is False
            clock[0] = ZONE.localize(datetime(2026, 12, 23, 20, 0))              # 8 PM: a new one
            q = await w.ask('puzzle', user=6)
            assert q['day'] != p['day'] and q['answer'] == '' and p['next'] == clock[0].timestamp()
            second = (await w.db.app_settings.find_one({'_id': 'puzzle'}))['film']
            assert second != right
            for who in (5, 6):
                q = await w.ask('puzzle/answer', {'day': q['day'], 'choice': second}, user=who)
            assert [x['points'] for x in q['board']] == [20, 10]
            clock[0] = ZONE.localize(datetime(2026, 12, 28, 9, 0))               # next week: empty list, and badges
            q = await w.ask('puzzle')
            assert q['board'] == []
            now = await w.db.app_settings.find_one({'_id': 'puzzle'})
            q = await w.ask('puzzle/answer', {'day': q['day'], 'choice': now['film']})
            assert [(x['points'], x['badge']) for x in q['board']] == [(10, True)]
    run(work)


@needs_db
def test_vote_and_pick(monkeypatch):
    async def work():
        from datetime import datetime
        from webapp.play import Play, ZONE
        clock = [ZONE.localize(datetime(2026, 12, 23, 9, 0))]
        monkeypatch.setattr(Play, 'now', lambda self: clock[0])
        async with World(auto=True) as w:
            assert (await w.ask('pick'))['film'] is None and (await w.ask('vote'))['ready'] is False
            for n in 'ABCDEF':
                await w.add(n, f'Film {n} 2026 720p mkv')
            await w.films.sync()
            v = await w.ask('vote')
            ids = [f['id'] for f in v['films']]
            assert len(set(ids)) == 4 and v['total'] == 0 and v['mine'] == ''
            await w.ask('vote', {'choice': ids[0]})
            await w.ask('vote', {'choice': ids[1]})                                # changing your mind is one vote
            v = await w.ask('vote', {'choice': ids[1]}, user=6)
            assert [f['id'] for f in v['films']] == ids and v['total'] == 2 and v['films'][1]['votes'] == 2 and v['mine'] == ids[1]
            other = next(i for i in w.films.films if i not in ids)
            await w.ask('vote', {'choice': other}, status=400)
            await w.films.set_state(ids[1], 'hidden')
            v = await w.ask('vote')
            assert len(v['films']) == 4 and v['total'] == 0 and v['mine'] == ''
            clock[0] = ZONE.localize(datetime(2026, 12, 27, 0, 1))
            assert (await w.ask('vote'))['total'] == 0 and await w.db.app_votes.count_documents({}) == 0
            seen = []
            for _ in range(5):                                                    # no film twice until all were shown
                seen.append((await w.ask('pick', {'seen': seen}))['film']['id'])
            assert len(set(seen)) == 5 and (await w.ask('pick', {'seen': seen}))['film']['id'] != seen[-1]
            calm = w.films.films[seen[0]]
            calm['info'] = {'title': 'Calm', 'genres': [35]}
            p = await w.ask('pick', {'mood': 'calm', 'seen': 'bad'})
            assert p['moods'] == ['calm'] and p['film']['id'] == seen[0]
            for path in ('pick', 'puzzle', 'vote'):
                r = await w.http.get(f'/app/{path}.jpg')
                assert r.status == 200 and r.content_type == 'image/jpeg'
        async with World(everyone=False) as w:
            for path in ('pick', 'puzzle', 'puzzle/answer', 'vote'):
                await w.ask(path, status=403)
    run(work)


@needs_db
def test_joining_keeps_saves_and_votes():
    async def work():
        async with World(auto=True) as w:
            for i, name in enumerate(('Rain Road 2026 720p mkv', 'Rain Rode 2026 1080p mkv', 'Film C 2026 720p mkv', 'VID 2034 mp4')):
                await w.add(f'j{i}', name)
            await w.films.sync()
            ids = {f['title']: f['_id'] for f in w.films.films.values()}
            road, rode, odd = ids['Rain Road'], ids['Rain Rode'], next(f['_id'] for f in w.films.films.values() if f['state'] == 'check')
            form = {'title': 'Rain Road', 'year': 2026, 'show': True, 'getfile': True}
            async def mine(user):
                return [f['id'] for f in (await w.ask('mine', user=user))['films']]
            for user, film in ((5, road), (6, rode), (7, road), (7, rode)):
                await w.ask('save', {'id': film, 'on': True}, user=user)
            await w.ask('vote', {'choice': road}, user=5)
            await w.ask('vote', {'choice': rode}, user=6)
            assert (await w.ask('admin/save', {**form, 'id': odd}, user=1))['id'] == road       # an unclear file joins
            assert await mine(5) == [road] and (await w.ask('vote', user=5))['mine'] == road
            assert (await w.ask('admin/save', {**form, 'id': rode}, user=1))['id'] == road      # two shown films become one
            assert [await mine(u) for u in (5, 6, 7)] == [[road]] * 3
            v = await w.ask('vote', user=6)
            assert v['mine'] == road and v['total'] == 2
            assert [f['id'] for f in (await w.ask('home'))['top']] == [road]
            assert await w.db.app_saves.count_documents({}) == 3 and len(w.films.films[road]['files']) == 3
    run(work)


@needs_db
def test_most_saved():
    async def work():
        async with World(auto=True) as w:
            for n in 'ABC':
                await w.add(n, f'Film {n} 2026 720p mkv')
            await w.films.sync()
            a, b, c = sorted(w.films.films, key=lambda i: w.films.films[i]['title'])
            async def top():
                return [f['id'] for f in (await w.ask('home'))['top']]
            assert await top() == []
            for user, film in ((5, a), (5, a), (5, a), (5, b), (6, b), (6, c), (7, c), (8, c)):     # A three times by one person is one
                await w.ask('save', {'id': film, 'on': True}, user=user)
            assert await top() == [c, b, a]
            for user in (6, 7):
                await w.ask('save', {'id': c, 'on': False}, user=user)
            assert (await top())[0] == b
            await w.db.app_saves.update_many({'film': b}, {'$set': {'at': time.time() - 8 * 86400}})   # last week's saves
            assert b not in await top()
            await w.films.set_state(c, 'hidden')
            assert await top() == [a]
    run(work)


@needs_db
def test_report():
    async def work():
        async with World() as w:
            assert (await w.ask('home'))['contact'] == 'https://t.me/someone'
            for bad in ({}, {'kind': 'x', 'text': 'hello'}, {'kind': 'file', 'text': '  a '}, {'kind': 'file', 'text': 'a' * 501}):
                await w.ask('report', bad, status=400)
            assert w.reports == []
            assert (await w.ask('report', {'kind': 'want', 'text': ' Film A '})) == {'sent': True}
            assert w.reports == [(5, 'Film request', 'Film A')]
            for _ in range(4):
                await w.ask('report', {'kind': 'file', 'text': 'again'})
            assert (await w.ask('report', {'kind': 'file', 'text': 'again'})) == {'slow': True} and len(w.reports) == 5
            w.can_send = False
            await w.ask('report', {'kind': 'file', 'text': 'again'}, user=6, status=400)
    run(work)


@needs_db
def test_new_film_alerts():
    from webapp.alerts import Alerts, message

    async def work():
        got, blocked = [], set()

        async def send(user, text, picture):
            got.append((user, text, picture))
            return user not in blocked
        async with World(auto=True) as w:
            alerts = Alerts(w.films, send, lambda user: user != 9)
            for user, langs in ((5, ['ta']), (6, ['all']), (7, ['ml', 'zz', 3]), (8, []), (9, ['all']), (10, ['ta', 'other']), (11, ['ko'])):
                assert (await w.ask('alerts', {'langs': langs, 'lang': 'hi' if user == 6 else 'x'}, user=user))['alerts'] == [x for x in langs if x in ('ta', 'ml', 'all', 'other', 'ko')]
            assert (await w.ask('home', user=5))['alerts'] == ['ta'] and (await w.ask('home', user=8))['alerts'] == []
            assert (await w.ask('alerts', {'langs': 'ta'}, user=8))['alerts'] == []
            await w.add('old', 'Old One 2019 Tamil 720p mkv')
            await w.films.sync()
            old = next(iter(w.films.films.values()))
            del old['told']                                             # a film from before alerts
            await w.db.app_films.update_one({'_id': old['_id']}, {'$unset': {'told': ''}})
            assert await alerts.check(time.time() + 999) == 0 and got == []
            await w.add('a', 'Film A 2026 Tamil 720p mkv')
            await w.add('b', 'Film <B> 2026 Hindi 720p mkv')
            await w.add('c', 'VID 2034 mp4')
            await w.films.sync()
            assert await alerts.check() == 0                            # still uploading
            assert await alerts.check(time.time() + 301) == 3
            assert [u for u, _, _ in got] == [5, 6, 10]
            assert 'Film A' in got[0][1] and 'Tamil' in got[0][1] and 'Hindi' not in got[0][1] and 'New Movies' in got[0][1]
            assert 'Film A' in got[1][1] and 'Hindi' in got[1][1] and 'VID' not in got[1][1] and 'ऐप में नया' in got[1][1]
            assert await alerts.check(time.time() + 999) == 0 and len(got) == 3      # once only
            await w.add('a2', 'Film A 2026 Tamil 1080p mkv')                         # another quality is not a new film
            await w.films.sync()
            assert await alerts.check(time.time() + 999) == 0
            got.clear()
            await w.add('k', 'Film K 2026 Korean 720p mkv')
            await w.add('i', 'Film I 2026 Indonesian + Hindi 720p mkv')
            await w.add('n', 'Film N 2026 720p mkv')                                 # nobody knows its language
            await w.films.sync()
            assert await alerts.check(time.time() + 301) == 3 and [u for u, _, _ in got] == [6, 10, 11]
            assert 'Film K</b> (2026) · Korean' in got[1][1] and 'Indonesian' in got[1][1] and 'Film N' not in got[1][1] and 'Film N' in got[0][1]
            assert 'Film K' in got[2][1] and 'Film I' not in got[2][1]
            blocked.add(6)
            await w.add('d', 'Film D 2026 Malayalam 720p mkv')
            await w.films.sync()
            assert await alerts.check(time.time() + 301) == 1 and (await w.ask('home', user=6))['alerts'] == []
            again = Films(w.db, [w.db.andi, w.db.andi2])                              # after a restart
            await again.load()
            assert await Alerts(again, send).check(time.time() + 999) == 0
        cards = [{'title': f'<F{i}>', 'year': 2026, 'langs': ['ta']} for i in range(100)]
        text = message(cards, 'en')
        assert '&lt;F0&gt;' in text and text.endswith('+ 85') and len(text) < 4000
    run(work)


@needs_db
def test_report_channel():
    asyncio.set_event_loop(asyncio.new_event_loop())     # Pyrogram needs one while it loads
    pytest.importorskip('pyrogram')
    from types import SimpleNamespace as N
    from pyrogram.enums import ChatMemberStatus, ParseMode
    from pyrogram.parser import Parser
    from webapp.reports import buttons, changed, is_admin, message, reporter, runs_channel

    async def work():
        sent, blocked = [], set()

        class Bot:
            async def send_message(self, chat_id, text, **more):
                if chat_id in blocked:
                    raise RuntimeError
                sent.append((chat_id, text))

            async def get_chat_member(self, chat_id, person):
                if person == 1:
                    raise RuntimeError
                return N(status=ChatMemberStatus.OWNER if chat_id == -5 else ChatMemberStatus.MEMBER)
        async with World() as w:
            person = {'id': 5, 'first_name': '<b>A', 'username': 'abc'}
            send = reporter(Bot(), w.db.app_settings, [1, 2], 'boss', -9)
            assert await send(person, 'Film request', '<a href="x">hi</a>') and [c for c, _ in sent] == ['boss']
            assert 'Report 1: Film request' in sent[0][1] and '&lt;a href' in sent[0][1] and '&lt;b&gt;A' in sent[0][1]
            for channel, stop, goes_to in ((None, 'boss', [1, 2]), (None, 1, [2]), (None, 2, [-9]), (-5, None, [-5]), (-5, -5, [-9])):
                await w.db.app_settings.update_one({'_id': 'reports'}, {'$set': {'chat': channel}})
                blocked.add(stop)
                sent.clear()
                assert await send(person, 'x', 'y') is True and [c for c, _ in sent] == goes_to
            assert 'Report 6' in sent[0][1]
            blocked.difference_update({'boss', 1, 2})
            sent.clear()
            assert await send(person, 'x', 'y') is True and [c for c, _ in sent] == [-9]      # never a person's chat
            blocked.add(-9)
            assert await send(person, 'x', 'y') is False
        assert await runs_channel(Bot(), -5, [1, 2]) is True and await runs_channel(Bot(), -6, [1, 2]) is False

        # Changing the status keeps the rest of the message, also after Telegram has read it.
        async def read(text):
            got = await Parser(N(parse_mode=ParseMode.HTML, resolve_peer=peer)).parse(text, ParseMode.HTML)
            return got['message'], got['entities']

        async def peer(user_id):
            from pyrogram import raw
            return raw.types.InputPeerUser(user_id=user_id, access_hash=0)
        first = message(3, person, 'Film request', 'Film <A>\nsecond line')
        fixed = changed(first, 'fixed', '<Admin>')
        before, after = (await read(first))[0].split('\n'), (await read(fixed))[0].split('\n')
        assert before[0] == '🔴 New #new' and after[0] == '🟢 Fixed #fixed · <Admin>' and before[1:] == after[1:]
        assert changed(fixed, 'new', 'x') == first
        assert [b.callback_data for b in buttons('new').inline_keyboard[0]] == ['report#working', 'report#fixed']
        assert is_admin(N(id=1, username=None), [1], 'Boss') and is_admin(N(id=7, username='boss'), [1], 'Boss')
        assert not is_admin(N(id=7, username=None), [1], '') and not is_admin(None, [1], 'Boss')
    run(work)


@needs_db
def test_many_files_need_no_approval():
    async def work():
        async with World(auto=True) as w:
            for i in range(100):
                await w.add(f'f{i}', f'Film Number {i // 2} 2026 Malayalam {(480, 720)[i % 2]}p mkv')
            await w.add('odd', 'VID 2034 mp4')
            await w.films.sync()
            assert len((await w.ask('search'))['films']) == 50
            assert (await w.ask('home', user=1))['todo'] == {'waiting': 0, 'check': 1}
            assert 'todo' not in await w.ask('home')
            hide = next(f for f in w.films.films.values() if f['state'] == 'shown')
            await w.films.set_state(hide['_id'], 'hidden')
            await w.add('new', 'Another One 2026 720p mkv')
            await w.films.sync()
            assert hide['state'] == 'hidden' and len((await w.ask('search'))['films']) == 50
        async with World() as w:
            await w.add('a', 'Rain Road 2026 720p mkv')
            await w.films.sync()
            assert (await w.ask('home', user=1))['todo'] == {'waiting': 1, 'check': 0} and not (await w.ask('search'))['films']
            await w.ask('admin/auto', {'on': True}, user=1)     # films already waiting show too
            assert len((await w.ask('search'))['films']) == 1
    run(work)


@needs_db
def test_admin_edits():
    async def work():
        async with World() as w:
            async def save(status=200, **data):
                return await w.ask('admin/save', {'show': True, 'getfile': True, **data}, user=1, status=status)
            await save(400, title=' ')
            await save(400, title='A', year='27')
            await save(400, title='A', cinema='2027-03-10', ott='2027-02-20')
            await save(400, title='A', ott='soon')
            await save(400, title='A', trailer='https://evil.com/x')
            one = await save(title='Rain Road', year='2027', ott='2099-02-20', lang='kn', tonight=True, trailer='https://youtu.be/abcdefghijk')
            assert one['trailer'] == 'abcdefghijk'
            await save(400, title='rain road', year='2027')                 # already there
            two = await save(title='Paper Kites', year='2026', tonight=True)
            assert [f['title'] for f in w.films.films.values() if f['tonight']] == ['Paper Kites']
            assert (await w.ask('home'))['ott'][0]['id'] == one['id']
            # A file with an unclear name joins the film the admin names.
            await w.add('x', 'VID 2034 mp4')
            await w.films.sync()
            odd = next(f for f in w.films.films.values() if f['state'] == 'check')
            joined = await save(id=odd['_id'], title='Rain Road', year='2027')
            assert len(joined['files']) == 1 and joined['id'] == one['id'] and odd['_id'] not in w.films.films
            await w.films.sync()
            assert len(w.films.films) == 2
            await w.ask('admin/remove', {'id': joined['id']}, user=1, status=400)   # it has a file
            await w.ask('admin/remove', {'id': two['id']}, user=1)
            assert await w.db.app_films.count_documents({}) == 1
            await w.ask('save', {'id': joined['id'], 'on': True})
            assert [f['id'] for f in (await w.ask('mine'))['films']] == [joined['id']]
            await w.ask('save', {'id': joined['id'], 'on': False})
            assert (await w.ask('mine'))['films'] == []
    run(work)


@needs_db
def test_posters():
    async def work():
        import base64
        def data(mark=b'a', size=50):
            return 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8\xff' + mark * size + b'\xff\xd9').decode()
        async with World(auto=True) as w:
            await w.add('a', 'Rain Road 2026 720p mkv')
            await w.films.sync()
            film = next(iter(w.films.films.values()))
            del film['poster']                                          # saved before posters existed
            await w.ask('admin/poster', {'id': film['_id'], 'poster': data()}, status=403)
            for bad in ('', None, 'x', data()[:-8], 'data:image/svg+xml;base64,PHN2Zz4=', data(size=500_000)):
                await w.ask('admin/poster', {'id': film['_id'], 'poster': bad}, user=1, status=400)
            first = (await w.ask('admin/poster', {'id': film['_id'], 'poster': data()}, user=1))['poster']
            r = await w.http.get(first)
            assert r.status == 200 and r.content_type == 'image/jpeg' and (await r.read())[3:4] == b'a'
            assert (await w.ask('home'))['hero']['poster'] == first
            form = {'id': film['_id'], 'title': 'Rain Road', 'year': 2026, 'show': True, 'getfile': True}
            assert (await w.ask('admin/save', form, user=1))['poster'] == first       # an edit keeps it
            assert film['looked'] is False                                             # TMDB can still add details later
            second = (await w.ask('admin/save', {**form, 'poster': data(b'b')}, user=1))['poster']
            assert second != first and (await w.http.get(first)).status == 404
            await w.add('x', 'VID 2034 mp4')
            await w.films.sync()
            odd = next(f for f in w.films.films.values() if f['state'] == 'check')
            joined = await w.ask('admin/save', {**form, 'id': odd['_id']}, user=1)     # joining keeps the poster
            assert joined['poster'] == second and (await w.http.get(second)).status == 200
            assert (await w.ask('admin/save', {**form, 'id': joined['id'], 'poster': ''}, user=1))['poster'] == ''
            new = await w.ask('admin/save', {'title': 'New One', 'show': True, 'poster': data()}, user=1)
            await w.ask('admin/remove', {'id': new['id']}, user=1)
            assert await w.db.app_images.count_documents({}) == 0
    run(work)


@needs_db
def test_page_files():
    async def work():
        async with World() as w:
            for path in ('/app', '/app/app.js', '/app/app.css'):
                r = await w.http.get(path)
                assert r.status == 200 and len(await r.text()) > 500
                assert (await w.http.get(path, headers={'If-None-Match': r.headers['ETag']})).status == 304
            assert (await w.http.get('/app/../info.py')).status == 404
    run(work)
