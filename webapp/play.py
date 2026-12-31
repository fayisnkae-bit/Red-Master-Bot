"""Pick for me, the daily puzzle with its weekly winners, and the group vote."""
import asyncio
import random
import time
import unicodedata
from datetime import datetime, timedelta
import pytz
from pymongo.errors import DuplicateKeyError
from .films import Problem

ZONE = pytz.timezone('Asia/Kolkata')
PUZZLE_HOUR = 20
POINTS = 10
OPTIONS = 4
VOTE_FILMS = 4
# TMDB's genre numbers
MOODS = {'big': {12, 28, 14, 878}, 'awake': {53, 27, 9648, 80}, 'think': {18, 36, 99, 10752}, 'calm': {35, 10751, 10749, 16, 10402}}


def week_of(day):
    """The Sunday that starts the week, as text, so that later weeks sort later."""
    return str(day - timedelta(days=(day.weekday() + 1) % 7))


def scramble(title):
    """The title with the letters of each word mixed. Vowel signs stay with their letter."""
    words = []
    for word in title.upper().split():
        letters = []
        for c in word:
            if letters and unicodedata.category(c).startswith('M'):
                letters[-1] += c
            else:
                letters.append(c)
        mixed = letters[:]
        for _ in range(10):
            random.shuffle(mixed)
            if mixed != letters:
                break
        words.append(''.join(mixed))
    return ' '.join(words)


class Play:
    def __init__(self, films, db):
        self.films, self.settings = films, db.app_settings
        self.plays, self.votes = db.app_plays, db.app_votes
        self.lock = asyncio.Lock()

    def now(self):
        return datetime.now(ZONE)

    def ready(self):
        """Films people can open and get. Two films with one name would make a puzzle unfair, so only one counts."""
        names = {}
        for film in self.films.shown():
            if film['files'] and not film.get('series'):
                names.setdefault(self.films.title(film).lower(), film)
        return list(names.values())

    # Pick for me

    def pick(self, mood='', seen=()):
        films = self.ready()
        def suits(film, name):
            return bool(MOODS[name] & set(film['info'].get('genres', [])))
        moods = [m for m in MOODS if any(suits(f, m) for f in films)]
        pool = [f for f in films if mood not in MOODS or suits(f, mood)]
        pool = [f for f in pool if f['_id'] not in seen] or [f for f in pool if f['_id'] not in seen[-1:]] or pool
        return {'moods': moods, 'film': self.films.card(random.choice(pool)) if pool else None}

    # Daily puzzle

    def puzzle_day(self):
        return (self.now() + timedelta(hours=24 - PUZZLE_HOUR)).date()

    def _clue(self, film):
        info, card = film['info'], self.films.card(film)
        scene = (info.get('scenes') or [info.get('backdrop')])[0]
        if scene:
            return 'scene', scene
        if card['poster']:
            return 'poster', card['poster']
        return 'letters', scramble(self.films.title(film))

    async def _puzzle(self):
        day = str(self.puzzle_day())
        async with self.lock:
            now = await self.settings.find_one({'_id': 'puzzle'}) or {}
            if now.get('day') == day and (self.films.visible(now['film']) or await self.plays.find_one({'day': day})):
                return now
            films = self.ready()
            if len(films) < OPTIONS:
                return None
            past = now.get('past', [])
            clues = {f['_id']: self._clue(f) for f in films}
            fresh = [f for f in films if f['_id'] not in past] or [f for f in films if f['_id'] not in past[-1:]]
            # A scene makes the best puzzle, then a poster, then mixed letters.
            best = min((('scene', 'poster', 'letters').index(clues[f['_id']][0]) for f in fresh))
            film = random.choice([f for f in fresh if ('scene', 'poster', 'letters').index(clues[f['_id']][0]) == best])
            options = random.sample([f for f in films if f is not film], OPTIONS - 1) + [film]
            random.shuffle(options)
            kind, clue = clues[film['_id']]
            now = {'day': day, 'week': week_of(self.puzzle_day()), 'film': film['_id'], 'kind': kind, 'clue': clue,
                   'options': [{'id': f['_id'], 'title': self.films.title(f)} for f in options], 'past': (past + [film['_id']])[-60:]}
            await self.settings.replace_one({'_id': 'puzzle'}, now, upsert=True)
            await self.plays.delete_many({'week': {'$lt': week_of(self.puzzle_day() - timedelta(days=14))}})
            return now

    async def _board(self, week, most):
        return await self.plays.aggregate([
            {'$match': {'week': week, 'right': True}}, {'$sort': {'at': 1}},
            {'$group': {'_id': '$user', 'name': {'$last': '$name'}, 'points': {'$sum': POINTS}, 'at': {'$last': '$at'}}},
            {'$sort': {'points': -1, 'at': 1}}, {'$limit': most}]).to_list(None)

    async def puzzle(self, user):
        now, day = await self._puzzle(), self.puzzle_day()
        top = await self._board(week_of(day), 10)
        badges = {w['_id'] for w in await self._board(week_of(day - timedelta(days=7)), 3)}
        board = [{'name': w['name'], 'points': w['points'], 'badge': w['_id'] in badges, 'me': w['_id'] == user['id']} for w in top]
        if not now:
            return {'ready': False, 'need': OPTIONS, 'board': board}
        mine = await self.plays.find_one({'_id': f"{now['day']}:{user['id']}"})
        start = datetime.combine(day, datetime.min.time()) + timedelta(hours=PUZZLE_HOUR)
        out = {'ready': True, 'day': now['day'], 'kind': now['kind'], 'clue': now['clue'], 'options': now['options'],
               'next': int(ZONE.localize(start).timestamp()), 'board': board, 'answer': ''}
        if mine:
            out.update(answer=mine['choice'], right=mine['right'], film=now['film'], points=POINTS,
                       title=next(o['title'] for o in now['options'] if o['id'] == now['film']),
                       open=bool(self.films.visible(now['film'])))
        return out

    async def answer(self, user, day, choice):
        now = await self._puzzle()
        if not now or day != now['day']:
            raise Problem('There is a new puzzle now. Open it again.')
        if choice not in [o['id'] for o in now['options']]:
            raise Problem('Choose one of the films.')
        try:
            await self.plays.insert_one({
                '_id': f"{now['day']}:{user['id']}", 'day': now['day'], 'week': now['week'], 'user': user['id'],
                'name': str(user.get('first_name') or '').strip()[:24] or 'Member', 'choice': choice,
                'right': choice == now['film'], 'at': time.time()})
        except DuplicateKeyError:
            pass  # Only the first answer of the day counts.
        return await self.puzzle(user)

    # Group vote

    async def _ballot(self):
        week = week_of(self.now().date())
        async with self.lock:
            now = await self.settings.find_one({'_id': 'vote'}) or {}
            chosen = now['films'] if now.get('week') == week else []
            films = {f['_id']: f for f in self.ready()}
            keep = [i for i in chosen if i in films]
            others = [i for i in list(films)[:30] if i not in keep]     # the newest films
            keep += random.sample(others, min(len(others), max(0, VOTE_FILMS - len(keep))))
            if keep != chosen or now.get('week') != week:
                await self.settings.replace_one({'_id': 'vote'}, {'week': week, 'films': keep}, upsert=True)
                await self.votes.delete_many({'week': {'$lt': week}})
            return week, [films[i] for i in keep]

    async def vote(self, user, choice=''):
        week, films = await self._ballot()
        if len(films) < 2:
            return {'ready': False, 'need': 2}
        ids, key = [f['_id'] for f in films], f"{week}:{user['id']}"
        if choice:
            if choice not in ids:
                raise Problem('This film is not in the vote any more.')
            await self.votes.replace_one({'_id': key}, {'week': week, 'film': choice}, upsert=True)
        found = await self.votes.aggregate([{'$match': {'week': week, 'film': {'$in': ids}}},
                                            {'$group': {'_id': '$film', 'n': {'$sum': 1}}}]).to_list(None)
        count = {x['_id']: x['n'] for x in found}
        mine = (await self.votes.find_one({'_id': key}) or {}).get('film', '')
        return {'ready': True, 'films': [{**self.films.card(f), 'votes': count.get(f['_id'], 0)} for f in films],
                'total': sum(count.values()), 'mine': mine if mine in ids else ''}
