"""The app's page and its requests. Every request is checked against Telegram's signature."""
import hashlib
import hmac
import json
import logging
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import parse_qsl
from aiohttp import web
from . import alerts
from .films import Problem, short
from .play import Play

logger = logging.getLogger(__name__)
STATIC = Path(__file__).parent / 'static'
DAY = 24 * 3600
REPORTS = {'file': 'File does not work', 'wrong': 'Wrong film or language', 'want': 'Film request', 'other': 'Something else'}
POLICY = ("default-src 'none'; script-src 'self' https://telegram.org; connect-src 'self'; "
          "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
          "img-src 'self' data: https://image.tmdb.org; frame-src https://www.youtube-nocookie.com https://www.youtube.com; "
          "base-uri 'none'; form-action 'none'; frame-ancestors https://web.telegram.org https://*.telegram.org")


def telegram_user(init_data, bot_token, max_age=DAY):
    """The person Telegram says opened the app, or None if the signature is wrong or old."""
    try:
        fields = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        given = fields.pop('hash')
        text = '\n'.join(f'{k}={v}' for k, v in sorted(fields.items()))
        secret = hmac.new(b'WebAppData', bot_token.encode(), hashlib.sha256).digest()
        good = hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(good.encode(), given.encode()) or not -300 < time.time() - int(fields['auth_date']) < max_age:
            return None
        user = json.loads(fields['user'])
        return user if isinstance(user.get('id'), int) else None
    except (KeyError, ValueError, AttributeError):
        return None


class Limit:
    """At most `most` actions per person in `seconds`."""
    def __init__(self, most, seconds):
        self.most, self.seconds, self.seen = most, seconds, defaultdict(deque)

    def ok(self, who):
        now = time.monotonic()
        if len(self.seen) > 5000:
            self.seen = defaultdict(deque, {k: v for k, v in self.seen.items() if v and now - v[-1] < self.seconds})
        times = self.seen[who]
        while times and now - times[0] > self.seconds:
            times.popleft()
        if len(times) >= self.most:
            return False
        times.append(now)
        return True


def add_app(web_app, films, *, bot_token, bot_name, admins, everyone, banned, send, report, contact):
    """`send(user, file_id)` returns True when the file is sent, or False when the person must join or start the bot first.
    `report(user, kind, text)` returns True when an admin got the message."""
    asks, gets, reports = Limit(120, 60), Limit(20, 600), Limit(5, 3600)
    play = Play(films, films.db)

    def is_admin(user):
        name = (user.get('username') or '').lower()
        return user['id'] in admins or bool(name) and name in {str(a).lstrip('@').lower() for a in admins if isinstance(a, str)}

    def ask(path, admin=False):
        def wrap(work):
            async def handler(request):
                user = telegram_user(request.headers.get('X-Telegram-Data', ''), bot_token)
                if not user:
                    return web.json_response({'error': 'signin'}, status=401)
                boss = is_admin(user)
                if user['id'] in banned() or ((admin or not everyone) and not boss):
                    return web.json_response({'error': 'closed'}, status=403)
                if not asks.ok(user['id']):
                    return web.json_response({'error': 'slow'}, status=429)
                try:
                    data = await request.json()
                    if not isinstance(data, dict):
                        raise ValueError
                except ValueError:
                    return web.json_response({'error': 'bad'}, status=400)
                try:
                    return web.json_response(await work(user, data, boss))
                except Problem as e:
                    return web.json_response({'error': 'told', 'text': str(e)}, status=400)
                except Exception:
                    logger.exception(f'App request {path} failed')
                    return web.json_response({'error': 'failed'}, status=500)
            web_app.router.add_post('/app/api/' + path, handler)
            return work
        return wrap

    @ask('home')
    async def home(user, data, boss):
        return {**films.home(boss), 'top': await films.most_saved(), 'contact': contact, 'admin': boss, 'saved': await films.saved(user['id']),
                'alerts': await alerts.chosen(films.users, user['id']), **({'todo': films.to_do()} if boss else {})}

    @ask('search')
    async def search(user, data, boss):
        genre = data.get('genre')
        return films.search(str(data.get('q') or '')[:80], genre if isinstance(genre, int) else 0, str(data.get('lang') or ''), boss)

    @ask('film')
    async def film(user, data, boss):
        found = films.visible(data.get('id'), boss)
        if not found:
            raise Problem('This film is not in the app any more.')
        return films.page(found, str(data.get('lang') or 'en'))

    @ask('trailers')
    async def trailers(user, data, boss):
        return {'films': films.trailers()}

    @ask('mine')
    async def mine(user, data, boss):
        found = [films.visible(i, boss) for i in reversed(await films.saved(user['id']))]
        return {'films': [films.card(f) for f in found if f]}

    @ask('save')
    async def save(user, data, boss):
        if data.get('on') and not films.visible(data.get('id'), boss):
            raise Problem('This film is not in the app any more.')
        await films.save(user['id'], str(data.get('id'))[:40], bool(data.get('on')))
        return {'ok': True}

    @ask('get')
    async def get(user, data, boss):
        found = films.visible(data.get('id'), boss)
        file = next((f for f in found['files'] if short(f['id']) == data.get('file')), None) if found and found['getfile'] else None
        if not file:
            raise Problem('This file is not in the app any more.')
        if not gets.ok(user['id']):
            return {'slow': True}
        chat = f'https://t.me/{bot_name()}'
        if await send(user, file['id']):
            return {'sent': True, 'chat': chat}
        # The bot's own file link shows the join message, then sends the file.
        return {'sent': False, 'chat': f"{chat}?start=file_{file['id']}"}

    @ask('alerts')
    async def new_films(user, data, boss):
        return {'alerts': await alerts.choose(films.users, user['id'], data.get('langs'), data.get('lang'))}

    @ask('report')
    async def send_report(user, data, boss):
        text = str(data.get('text') or '').strip()
        if data.get('kind') not in REPORTS or not 3 <= len(text) <= 500:
            raise Problem('Write a few words about the problem.')
        if not reports.ok(user['id']):
            return {'slow': True}
        if not await report(user, REPORTS[data['kind']], text):
            raise Problem('The report could not be sent. Tap Contact admin instead.')
        return {'sent': True}

    @ask('pick')
    async def pick(user, data, boss):
        seen = data.get('seen')
        return play.pick(str(data.get('mood') or ''), [i for i in seen if isinstance(i, str)][-200:] if isinstance(seen, list) else [])

    @ask('puzzle')
    async def puzzle(user, data, boss):
        return await play.puzzle(user)

    @ask('puzzle/answer')
    async def puzzle_answer(user, data, boss):
        return await play.answer(user, data.get('day'), data.get('choice'))

    @ask('vote')
    async def vote(user, data, boss):
        return await play.vote(user, str(data.get('choice') or ''))

    @ask('admin/list', admin=True)
    async def admin_list(user, data, boss):
        return films.admin_list(str(data.get('state') or ''), str(data.get('q') or '')[:80])

    @ask('admin/options', admin=True)
    async def admin_options(user, data, boss):
        if not films.tmdb:
            raise Problem('Film details are not switched on yet.')
        year = str(data.get('year') or '')
        film = films.films.get(data.get('id')) if isinstance(data.get('id'), str) else None
        return {'films': await films.tmdb.options(str(data.get('title') or '')[:120], int(year) if year.isdigit() else None, bool(film and film.get('series')))}

    @ask('admin/save', admin=True)
    async def admin_save(user, data, boss):
        return await films.edit(data)

    @ask('admin/state', admin=True)
    async def admin_state(user, data, boss):
        return await films.set_state(data.get('id'), data.get('state'))

    @ask('admin/public', admin=True)
    async def admin_public(user, data, boss):
        return await films.set_public(data.get('id'), data.get('on') is True)

    @ask('admin/poster', admin=True)
    async def admin_poster(user, data, boss):
        return await films.set_poster(data.get('id'), data.get('poster'))

    @ask('admin/remove', admin=True)
    async def admin_remove(user, data, boss):
        await films.remove(data.get('id'))
        return {'ok': True}

    @ask('admin/auto', admin=True)
    async def admin_auto(user, data, boss):
        await films.set_auto(data.get('on'))
        return {'ok': True}

    async def image(request):
        body = await films.image(request.match_info['id'])
        if not body:
            raise web.HTTPNotFound()
        # A new poster gets a new address, so phones can keep this one.
        return web.Response(body=body, content_type='image/jpeg', headers={
            'Cache-Control': 'public, max-age=31536000, immutable', 'X-Content-Type-Options': 'nosniff'})
    web_app.router.add_get('/app/img/{id:[0-9a-f]{24}}.jpg', image)

    def static(name, kind):
        body = (STATIC / name).read_bytes()
        mark = '"' + hashlib.sha256(body).hexdigest()[:16] + '"'

        async def handler(request):
            headers = {'Cache-Control': 'no-cache', 'ETag': mark, 'X-Content-Type-Options': 'nosniff',
                       'Referrer-Policy': 'strict-origin-when-cross-origin'}
            if kind == 'text/html':
                headers['Content-Security-Policy'] = POLICY
            if request.headers.get('If-None-Match', '').replace('W/', '') == mark:
                return web.Response(status=304, headers=headers)
            if kind == 'image/jpeg':
                return web.Response(body=body, content_type=kind, headers={**headers, 'Cache-Control': 'public, max-age=86400'})
            response = web.Response(body=body, content_type=kind, charset='utf-8', headers=headers)
            response.enable_compression()
            return response
        return handler

    web_app.router.add_get('/app', static('index.html', 'text/html'))
    web_app.router.add_get('/app/app.js', static('app.js', 'text/javascript'))
    web_app.router.add_get('/app/app.css', static('app.css', 'text/css'))
    for name in ('pick', 'puzzle', 'vote'):
        web_app.router.add_get(f'/app/{name}.jpg', static(f'{name}.jpg', 'image/jpeg'))
