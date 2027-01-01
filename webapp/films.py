"""The app's film list. It follows the bot's indexed files and adds film details.

Only `app_films`, `app_users`, `app_settings`, `app_images`, `app_saves`, `app_plays` and `app_votes` are written here. The bot's own collections are only read.
"""
import asyncio
import base64
import binascii
import hashlib
import logging
import re
import secrets
import time
from datetime import datetime
import pytz
from .parse import LANGS, alike, film_key, is_video, norm, parse, series_key

logger = logging.getLogger(__name__)
SHOWN, WAITING, CHECK, HIDDEN = 'shown', 'waiting', 'check', 'hidden'
STATES = (SHOWN, WAITING, CHECK, HIDDEN)
APP_LANGS = ('en', 'ml', 'hi', 'kn', 'te')
ALL_LANGS = (*APP_LANGS, *(x for x in LANGS if x not in APP_LANGS))
READER = 4  # Raise this when parse() changes, so names it already read are read again.
MAX_PICTURE = 400_000
WEEK = 7 * 24 * 3600
SERIES_ONLY = -1  # the app sends this in place of a TMDB genre
YOUTUBE = re.compile(r'(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:[^#]*&)?v=|embed/|shorts/|live/))([\w-]{11})(?![\w-])')


class Problem(Exception):
    """Something the person can fix. The text is shown to them."""


def today():
    return datetime.now(pytz.timezone('Asia/Kolkata')).strftime('%Y-%m-%d')


def short(file_id):
    return hashlib.sha256(file_id.encode()).hexdigest()[:16]


def youtube_id(link):
    link = (link or '').strip()
    if not link:
        return ''
    found = YOUTUBE.search(link)
    if found:
        return found.group(1)
    if re.fullmatch(r'[\w-]{11}', link):
        return link
    raise Problem('That trailer link is not a YouTube link.')


def day(value):
    value = (value or '').strip()
    if value:
        try:
            datetime.strptime(value, '%Y-%m-%d')
        except ValueError:
            raise Problem('Write the date as year-month-day.')
    return value


def picture(data):
    """The bytes of a poster sent by the app, which always sends a small JPEG."""
    try:
        body = base64.b64decode(str(data).removeprefix('data:image/jpeg;base64,'), validate=True)
    except (binascii.Error, ValueError):
        body = b''
    if not body.startswith(b'\xff\xd8\xff') or not body.rstrip(b'\0').endswith(b'\xff\xd9'):
        raise Problem('This picture could not be read. Choose a JPG or PNG picture.')
    if len(body) > MAX_PICTURE:
        raise Problem('This picture is too big.')
    return body


def is_series(film):
    return bool(film and film.get('series'))


def read_file(file_id, name, size, caption):
    """(key, what the name says, entry). Files with the same key belong together. Unclear names never join each other: each waits for an admin."""
    got = parse(name, caption)
    entry = {'id': file_id, 'q': got['quality'], 'langs': got['langs'], 'size': size, 'name': name}
    if got['series']:
        entry.update(s=got['season'], e=got['episode'], to=got['last'])
    if not got['named']:
        return 'file:' + short(file_id), got, entry
    return series_key(got['title']) if got['series'] else film_key(got['title'], got['year']), got, entry


class Films:
    def __init__(self, db, sources, tmdb=None):
        self.films_col, self.users, self.settings_col = db.app_films, db.app_users, db.app_settings
        self.db, self.images, self.saves = db, db.app_images, db.app_saves
        self.sources = sources  # the bot's file collections
        self.tmdb = tmdb
        self.films = {}
        self.auto = True  # new films with a clear name show without waiting for an admin
        self.lock = asyncio.Lock()
        self.counts = None
        self.reader = READER

    async def load(self):
        self.films = {f['_id']: f async for f in self.films_col.find({})}
        saved = await self.settings_col.find_one({'_id': 'app'}) or {}
        self.auto = bool(saved.get('auto', True))
        self.reader = saved.get('reader', 1)

    async def run(self, every=60):
        while True:
            try:
                await self.sync()
                await self.look_up()
            except Exception:
                logger.exception('App film list: this round failed')
            await asyncio.sleep(every)

    # Following the indexed files

    async def sync(self):
        counts = [await c.estimated_document_count() for c in self.sources]
        newest = [await c.find_one({}, {'_id': 1}, sort=[('$natural', -1)]) for c in self.sources]
        mark = (counts, newest)
        if mark == self.counts:
            return
        rows = {}
        for source in self.sources:
            async for row in source.find({}, {'file_name': 1, 'file_size': 1, 'mime_type': 1, 'file_type': 1, 'caption': 1}):
                rows.setdefault(row['_id'], row)
        async with self.lock:
            for film in list(self.films.values()):
                keep = [x for x in film['files'] if x['id'] in rows]
                if len(keep) != len(film['files']):
                    if keep or film.get('manual') or film['state'] in (SHOWN, HIDDEN):
                        await self._put(film, files=keep)
                    else:
                        await self._drop(film)
            moved, gone = await self._read_again(rows) if self.reader != READER else (set(), [])
            known = {x['id'] for f in self.films.values() for x in f['files']}
            by_key = {k: f for f in self.films.values() for k in f['keys']}
            new = {}
            for file_id, row in rows.items():
                name = row.get('file_name') or ''
                if file_id in known or not is_video(name, row.get('mime_type'), row.get('file_type')):
                    continue
                key, got, entry = read_file(file_id, name, row.get('file_size') or 0, row.get('caption'))
                there = by_key.get(key)
                if file_id in moved and there and not there.get('only_admins') and there['state'] != HIDDEN:
                    key = '#admins:' + key  # Files that come out of a wrong entry don't go public by themselves.
                new.setdefault(key, []).append((got, entry))
            await self._add_files(by_key, new, moved)
            await self._forget(by_key, gone)
            if self.reader != READER:
                await self.settings_col.update_one({'_id': 'app'}, {'$set': {'reader': READER}}, upsert=True)
                self.reader = READER
            await self._show_waiting()
        self.counts = mark

    async def _add_files(self, by_key, new, moved):
        """Each film is written once, with all its new files. `moved` files were in the app before, so nobody is told about them."""
        made = []
        for key, found in new.items():
            entries = [entry for _, entry in found]
            if key in by_key:
                await self._put(by_key[key], files=by_key[key]['files'] + entries)
                continue
            got = found[0][0]
            years = [g['year'] for g, _ in found if g['year']]
            film = self.blank(title=got['title'] or entries[0]['name'], year=min(years, default=None), keys=[key], files=entries,
                              series=got['series'] and got['named'],
                              # New series, and files from wrong entries, wait until an admin shows them to everyone.
                              only_admins=got['series'] or any(e['id'] in moved for e in entries), told=all(e['id'] in moved for e in entries),
                              state=(SHOWN if self.auto else WAITING) if got['named'] else CHECK)
            by_key[key] = film
            made.append(film)
        for i in range(0, len(made), 500):
            await self.films_col.insert_many([dict(f) for f in made[i:i + 500]])
            self.films.update((f['_id'], f) for f in made[i:i + 500])

    async def _show_waiting(self):
        if self.auto:
            for film in [f for f in self.films.values() if f['state'] == WAITING]:
                await self._put(film, state=SHOWN)

    async def _read_again(self, rows):
        """Correct names that an older parse() read. Returns the files that must be put in the list again.

        Films an admin edited or hid keep their files. In films TMDB knows, only files that are surely wrong leave."""
        moved, gone = set(), []
        for film in list(self.films.values()):
            read = {f['id']: read_file(f['id'], rows[f['id']].get('file_name') or '', f['size'], rows[f['id']].get('caption'))
                    for f in film['files'] if f['id'] in rows}
            files = [{**f, **{k: v for k, v in read[f['id']][2].items() if k != 'name'}} if f['id'] in read else f for f in film['files']]
            change = {'files': files} if files != film['files'] else {}
            if not film['manual'] and film['state'] != HIDDEN and film['files']:
                keys = {i: r[0] for i, r in read.items()}
                key, got, _ = read.get(film['files'][0]['id']) or (film['keys'][0], None, None)
                if got and got['clear'] and not film['info'] and key not in film['keys'] and film['state'] != CHECK \
                        and not any(key in f['keys'] for f in self.films.values()):
                    change.update(title=got['title'], year=got['year'], keys=[key], looked=False)
                own = change.get('keys', film['keys'])
                def stays(f):
                    k = keys.get(f['id'], own[0])
                    return k in own or bool(film['info']) and not k.startswith(('file:', '#series:'))
                change['files'] = [f for f in files if stays(f)]
                moved |= {f['id'] for f in files if not stays(f)}
                if not change['files']:
                    gone.append((film, keys.get(film['files'][0]['id'])))
                    continue
            if change and any(film.get(k) != v for k, v in change.items()):
                await self._put(film, **change)
        for film, _ in gone:
            self.films.pop(film['_id'], None)
        return moved, gone

    async def _forget(self, by_key, gone):
        """Remove films that lost all their files. What people saved goes to the film that has the files now."""
        for film, key in gone:
            if film['state'] != CHECK and key in by_key:
                await self._join(film, by_key[key])
        for i in range(0, len(gone), 500):
            await self.films_col.delete_many({'_id': {'$in': [f['_id'] for f, _ in gone[i:i + 500]]}})

    @staticmethod
    def blank(**fields):
        return {'_id': secrets.token_hex(6), 'title': '', 'year': None, 'keys': [], 'files': [], 'state': WAITING,
                'getfile': True, 'tonight': False, 'manual': False, 'series': False, 'only_admins': False, 'looked': False, 'info': {}, 'lang': '',
                'trailer': '', 'cinema': '', 'ott': '', 'poster': '', 'told': False, 'added': time.time(), **fields}

    async def _put(self, film, **fields):
        await self.films_col.update_one({'_id': film['_id']}, {'$set': fields})
        film.update(fields)

    async def _drop(self, film):
        await self.films_col.delete_one({'_id': film['_id']})
        self.films.pop(film['_id'], None)
        if film.get('poster') and not any(f.get('poster') == film['poster'] for f in self.films.values()):
            await self.images.delete_one({'_id': film['poster']})

    async def _join(self, film, keep):
        """Remove `film`, whose files are now in `keep`. What people saved and voted for moves too."""
        gone, stays = film['_id'], keep['_id']
        await self.users.update_many({'saved': gone}, {'$addToSet': {'saved': stays}})
        await self.users.update_many({'saved': gone}, {'$pull': {'saved': gone}})
        for row in await self.saves.find({'film': gone}).to_list(None):
            await self.saves.update_one({'_id': row['_id'].replace(gone, stays)}, {'$setOnInsert': {'film': stays, 'at': row['at']}}, upsert=True)
        await self.saves.delete_many({'film': gone})
        await self.db.app_votes.update_many({'film': gone}, {'$set': {'film': stays}})
        await self._drop(film)

    async def _put_poster(self, film, body):
        """Give the film its own poster, or take it away when `body` is empty."""
        old, new = film.get('poster'), ''
        if body:
            new = secrets.token_hex(12)
            await self.images.insert_one({'_id': new, 'data': body})
        await self._put(film, poster=new)
        if old:
            await self.images.delete_one({'_id': old})

    async def image(self, image_id):
        found = await self.images.find_one({'_id': image_id})
        return bytes(found['data']) if found else None

    async def look_up(self):
        """Ask TMDB about films it has not been asked about yet."""
        if not self.tmdb:
            return
        failed = 0
        for film in [f for f in self.films.values() if not f['looked'] and f['state'] != CHECK]:
            try:
                info = await self._find(film)
            except Exception as e:
                logger.warning(f'Film details could not be read: {type(e).__name__} {e if isinstance(e, RuntimeError) else ""}')
                failed += 1
                if failed == 3:
                    return
                continue
            async with self.lock:
                if film['_id'] not in self.films or film['looked']:
                    continue
                twin = next((f for f in self.films.values() if info and f is not film and f['info'].get('tmdb') == info['tmdb'] and is_series(f) == is_series(film)
                             and bool(f.get('only_admins')) == bool(film.get('only_admins'))), None)
                if twin:
                    # The same film under two spellings.
                    await self._put(twin, keys=list(dict.fromkeys(twin['keys'] + film['keys'])), files=twin['files'] + film['files'],
                                    poster=twin.get('poster') or film.get('poster', ''))
                    await self._join(film, twin)
                    continue
                fields = {'looked': True, 'info': info}
                if film['state'] == WAITING and not info:
                    fields['state'] = CHECK
                await self._put(film, **fields)
            await asyncio.sleep(0.1)

    async def _find(self, film):
        langs = {x for f in film['files'] for x in f['langs']}
        tv = is_series(film)
        found = await self.tmdb.match(film['title'], film['year'], langs, tv)
        return (await self.tmdb.details(found, tv) or {}) if found else {}

    # What people see

    def dates(self, film):
        return film['cinema'] or film['info'].get('cinema', ''), film['ott'] or film['info'].get('ott', '')

    def title(self, film):
        return film['title'] if film['manual'] or not film['info'] else film['info']['title'] or film['title']

    def langs(self, film):
        first = self.original(film)
        spoken = [x for f in film['files'] for x in f['langs'] or [first]] or [first]
        found = [x for x in dict.fromkeys(spoken) if x]
        return sorted(found, key=lambda x: x != first)

    @staticmethod
    def original(film):
        return film['lang'] or film['info'].get('lang') or ''

    def card(self, film):
        info, (cinema, ott) = film['info'], self.dates(film)
        return {'id': film['_id'], 'title': self.title(film), 'year': film['year'] or info.get('year'), 'langs': self.langs(film),
                'poster': f"/app/img/{film['poster']}.jpg" if film.get('poster') else info.get('poster', ''), 'backdrop': info.get('backdrop', ''), 'rating': info.get('rating', 0),
                'genres': info.get('genres', []), 'runtime': info.get('runtime', 0), 'cinema': cinema, 'ott': ott,
                'trailer': film['trailer'] or info.get('trailer', ''), 'ready': bool(film['files'] and film['getfile']),
                **({'onlyAdmins': True} if film.get('only_admins') else {}),
                **({'series': len({f.get('s') for f in film['files']})} if is_series(film) else {})}

    def page(self, film, lang):
        info = film['info']
        story = info.get('story', {})
        files = sorted(film['files'], key=lambda f: (f.get('s') or 0, f.get('e') or 0, int(f['q'][:-1]) if f['q'] else 9999, f['size'])) if film['getfile'] else []
        return {**self.card(film), 'story': story.get(lang) or story.get('en', ''), 'cast': info.get('cast', []),
                'scenes': info.get('scenes', []),
                'files': [{'id': short(f['id']), 'q': f['q'], 'langs': f['langs'] or [x for x in [self.original(film)] if x], 'size': f['size'],
                           **({'s': f.get('s') or 1, 'e': f.get('e'), 'to': f.get('to')} if is_series(film) else {})} for f in files]}

    def shown(self, boss=False):
        return sorted((f for f in self.films.values() if self.is_shown(f, boss)), key=lambda f: -f['added'])

    @staticmethod
    def is_shown(film, boss=False):
        if film.get('only_admins') and not boss:
            return False
        # A film whose files were all removed from the bot leaves the app, unless an admin added it by hand.
        return film['state'] == SHOWN and bool(film['files'] or film['manual'])

    def home(self, boss=False):
        films, now = self.shown(boss), today()
        ready = [f for f in films if f['files']]
        hero = next((f for f in films if f['tonight']), None) or next((f for f in ready if f['info'].get('backdrop')), None) \
            or (ready or films or [None])[0]
        series, movies = [f for f in ready if is_series(f)], [f for f in ready if not is_series(f)]
        week = [f for f in movies if time.time() - f['added'] < WEEK][:15]
        def coming(i):
            return sorted((f for f in films if self.dates(f)[i] >= now), key=lambda f: self.dates(f)[i])[:15]
        rest = [f for f in movies if f not in week][:30]
        return {'hero': self.card(hero) if hero else None, 'week': [self.card(f) for f in week],
                'series': [self.card(f) for f in series[:15]],
                'ott': [self.card(f) for f in coming(1)], 'cinema': [self.card(f) for f in coming(0)],
                'more': [self.card(f) for f in rest],
                'langs': [x for x in ALL_LANGS if any(x in self.langs(f) for f in films)]}

    def search(self, query='', genre=0, lang='', boss=False):
        films = self.shown(boss)
        genres = sorted({g for f in films for g in f['info'].get('genres', [])})
        langs = [x for x in ALL_LANGS if any(x in self.langs(f) for f in films)]
        q = norm(query)
        pool = [f for f in films if (not genre or (is_series(f) if genre == SERIES_ONLY else genre in f['info'].get('genres', []))) and (not lang or lang in self.langs(f))]
        found, close = pool, False
        if q:
            found = [f for f in pool if q in norm(self.title(f)) or q in norm(f['title'])]
            if not found and len(q) > 2:
                def score(f):
                    names = [self.title(f), f['title'], *self.title(f).split()]
                    return max(alike(query, n) for n in names if len(norm(n)) > 2 or n == names[0])
                ranked = sorted(((score(f), f) for f in films), key=lambda x: -x[0])
                found = [f for s, f in ranked if s >= 0.65][:4]
                close = bool(found)
        return {'films': [self.card(f) for f in found[:200]], 'close': close, 'genres': genres, 'langs': langs, 'series': any(is_series(f) for f in films)}

    def trailers(self):
        cards = [self.card(f) for f in self.shown()]
        return [c for c in cards if c['trailer']][:60]

    def visible(self, film_id, boss=False):
        film = self.films.get(film_id) if isinstance(film_id, str) else None
        return film if film and self.is_shown(film, boss) else None

    async def saved(self, user_id):
        return (await self.users.find_one({'_id': user_id}) or {}).get('saved', [])

    async def save(self, user_id, film_id, on):
        change = {'$addToSet': {'saved': film_id}} if on else {'$pull': {'saved': film_id}}
        await self.users.update_one({'_id': user_id}, change, upsert=True)
        # One row for each save, with its time, to know what was saved most this week.
        row = {'_id': f'{user_id}:{film_id}'}
        if on:
            await self.saves.update_one(row, {'$setOnInsert': {'film': film_id, 'at': time.time()}}, upsert=True)
        else:
            await self.saves.delete_one(row)

    async def most_saved(self):
        rows = await self.saves.aggregate([
            {'$match': {'at': {'$gt': time.time() - WEEK}}},
            {'$group': {'_id': '$film', 'n': {'$sum': 1}, 'at': {'$max': '$at'}}},
            {'$sort': {'n': -1, 'at': -1}}, {'$limit': 50}]).to_list(None)
        found = [self.visible(r['_id']) for r in rows]
        return [self.card(f) for f in found if f][:10]

    # What admins do

    def to_do(self):
        states = [f['state'] for f in self.films.values()]
        return {'waiting': states.count(WAITING), 'check': states.count(CHECK)}

    def admin_row(self, film):
        cinema, ott = self.dates(film)
        return {**self.card(film), 'state': film['state'], 'tonight': film['tonight'], 'getfile': film['getfile'],
                'trailerLink': film['trailer'] and f"https://youtu.be/{film['trailer']}", 'lang': film['lang'], 'myCinema': film['cinema'],
                'myOtt': film['ott'], 'cinema': cinema, 'ott': ott, 'tmdb': film['info'].get('tmdb'), 'ownPoster': bool(film.get('poster')),
                'files': [{'name': f['name'], 'q': f['q'], 'size': f['size']} for f in film['files']]}

    def admin_list(self, state='', query=''):
        films = sorted(self.films.values(), key=lambda f: -f['added'])
        counts = {s: sum(f['state'] == s for f in films) for s in STATES}
        q = norm(query)
        found = [f for f in films if (not state or f['state'] == state) and (not q or q in norm(self.title(f)) or q in norm(f['title']))]
        return {'films': [self.admin_row(f) for f in found[:100]], 'total': len(found), 'counts': counts, 'auto': self.auto,
                'tmdb': bool(self.tmdb)}

    async def set_auto(self, on):
        await self.settings_col.update_one({'_id': 'app'}, {'$set': {'auto': bool(on)}}, upsert=True)
        self.auto = bool(on)
        async with self.lock:
            await self._show_waiting()

    async def set_state(self, film_id, state):
        async with self.lock:
            film = self._need(film_id)
            if state not in (SHOWN, HIDDEN):
                raise Problem('Choose Show or Hide.')
            await self._put(film, state=state, **({'tonight': False} if state == HIDDEN else {}))
        return self.admin_row(film)

    async def set_public(self, film_id, on):
        async with self.lock:
            film = self._need(film_id)
            await self._put(film, only_admins=not on)
        return self.admin_row(film)

    def _need(self, film_id):
        film = self.films.get(film_id) if isinstance(film_id, str) else None
        if not film:
            raise Problem('This film is not in the list any more.')
        return film

    async def edit(self, data):
        title = str(data.get('title') or '').strip()[:120]
        if not norm(title):
            raise Problem('Type the film name first.')
        year = str(data.get('year') or '').strip()
        if year and not re.fullmatch(r'(19|20)\d\d', year):
            raise Problem('Write the year with four numbers, like 2027.')
        cinema, ott, trailer = day(data.get('cinema')), day(data.get('ott')), youtube_id(data.get('trailer'))
        if cinema and ott and ott < cinema:
            raise Problem('The OTT date is before the cinema date.')
        body = picture(data['poster']) if data.get('poster') else None
        lang = data.get('lang') if data.get('lang') in ALL_LANGS else ''
        info, tmdb_id = None, data.get('tmdb')
        old = self._need(data['id']) if data.get('id') else None
        if self.tmdb and tmdb_id and (not old or old['info'].get('tmdb') != tmdb_id):
            info = await self.tmdb.details(int(tmdb_id), is_series(old))
        elif self.tmdb and not tmdb_id and not data.get('noinfo') and not (old and old['info']):
            info = await self._find({'series': is_series(old), 'title': title, 'year': int(year) if year else None, 'files': old['files'] if old else []}) or None
        async with self.lock:
            film = self._need(data['id']) if data.get('id') else None
            key = series_key(title) if is_series(film) else film_key(title, int(year) if year else None)
            other = next((f for f in self.films.values() if key in f['keys'] and f is not film), None)
            if other and not film:
                raise Problem('This film is already in the list.')
            fields = {'title': title, 'year': int(year) if year else None, 'lang': lang, 'cinema': cinema, 'ott': ott, 'trailer': trailer,
                      'state': SHOWN if data.get('show') else HIDDEN, 'getfile': bool(data.get('getfile')),
                      'tonight': bool(data.get('tonight') and data.get('show')), 'manual': True}
            if info is not None:
                fields.update(info=info, looked=True)
            elif data.get('noinfo'):
                fields.update(info={}, looked=True)
            elif self.tmdb:
                fields['looked'] = True
            if film and other:
                # The corrected name belongs to a film that is already here: put the files together.
                fields.update(keys=list(dict.fromkeys(film['keys'] + other['keys'])), files=film['files'] + other['files'],
                              added=max(film['added'], other['added']), poster=film.get('poster') or other.get('poster', ''))
                if info is None and not data.get('noinfo'):
                    fields['info'] = film['info'] or other['info']
                # The film people already see keeps its place, so nobody loses it from their list.
                if film['state'] != SHOWN or other['state'] == SHOWN:
                    film, other = other, film
                unused = {film.get('poster'), other.get('poster')} - {fields['poster'], '', None}
            elif film:
                fields['keys'] = list(dict.fromkeys(film['keys'] + [key]))
            if film:
                await self._put(film, **fields)
                if other:
                    await self._join(other, film)
                    await self.images.delete_many({'_id': {'$in': list(unused)}})
            else:
                film = self.blank(keys=[key], **fields)
                self.films[film['_id']] = film
                await self.films_col.insert_one(dict(film))
            if body or data.get('poster') == '':
                await self._put_poster(film, body)
            if film['tonight']:
                for f in self.films.values():
                    if f['tonight'] and f is not film:
                        await self._put(f, tonight=False)
        return self.admin_row(film)

    async def set_poster(self, film_id, data):
        body = picture(data)
        async with self.lock:
            film = self._need(film_id)
            await self._put_poster(film, body)
        return self.admin_row(film)

    async def remove(self, film_id):
        async with self.lock:
            film = self._need(film_id)
            if film['files']:
                raise Problem('This film has files in the bot. Hide it instead.')
            await self._drop(film)
