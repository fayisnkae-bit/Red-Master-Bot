"""What the bot remembers: seat numbers, films people wait for, and files that wait until someone joins the channel."""
import asyncio
import hashlib
import logging
import time
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from webapp.parse import alike, norm

logger = logging.getLogger(__name__)
FIRST_SEAT = 4
MOST_WAITS = 20
DAY = 24 * 3600


async def seat(db, chat_id, user_id):
    """This person's seat number in this group. The first one is 4. Someone who leaves and comes back keeps theirs."""
    seats, mine = db.bot_seats, f'{chat_id}:{user_id}'
    old = await seats.find_one({'_id': mine})
    if old:
        return old['seat']
    for _ in range(3):  # Two first members at the same moment can both try to make the counter
        try:
            count = await seats.find_one_and_update({'_id': str(chat_id)}, {'$inc': {'count': 1}}, upsert=True, return_document=ReturnDocument.AFTER)
            break
        except DuplicateKeyError:
            continue
    number = count['count'] + FIRST_SEAT - 1
    try:
        await seats.insert_one({'_id': mine, 'seat': number})
    except DuplicateKeyError:
        number = (await seats.find_one({'_id': mine}))['seat']
    return number


class Joins:
    """The file each person asked for before joining the channel."""
    def __init__(self, db):
        self.rows = db.bot_joins

    async def keep(self, user_id, payload, message_id):
        return await self.rows.find_one_and_update({'_id': user_id}, {'$set': {'payload': payload, 'message': message_id, 'at': time.time()}}, upsert=True)

    async def take(self, user_id):
        return await self.rows.find_one_and_delete({'_id': user_id})


def digits(text):
    return ''.join(c for c in text if c.isdigit())


class Waits:
    """Films people asked for that the bot does not have yet. `send(user_id, film)` tells one person."""
    def __init__(self, db, films, send=None, allowed=lambda user: True):
        self.rows, self.films, self.send, self.allowed = db.bot_waits, films, send, allowed

    @staticmethod
    def key(title, year):
        return hashlib.sha1(f"{norm(title)}:{year or ''}".encode()).hexdigest()[:12]

    async def count(self, title, year):
        return await self.rows.count_documents({'film': self.key(title, year)})

    async def has(self, user_id, title, year):
        return bool(await self.rows.find_one({'_id': f'{user_id}:{self.key(title, year)}'}))

    async def add(self, user_id, title, year):
        """False when this person already waits for too many films."""
        film = self.key(title, year)
        if not await self.rows.find_one({'_id': f'{user_id}:{film}'}) and await self.rows.count_documents({'user': user_id}) >= MOST_WAITS:
            return False
        await self.rows.update_one({'_id': f'{user_id}:{film}'}, {'$setOnInsert': {
            'user': user_id, 'film': film, 'title': title[:100], 'norm': norm(title), 'year': year, 'at': time.time()}}, upsert=True)
        return True

    async def of(self, user_id):
        return await self.rows.find({'user': user_id}).sort('at', 1).to_list(MOST_WAITS)

    async def remove(self, user_id, film):
        await self.rows.delete_one({'_id': f'{user_id}:{film}'})

    async def run(self, every=60):
        while True:
            try:
                await self.check()
            except Exception:
                logger.exception('Waiting list: this round failed')
            await asyncio.sleep(every)

    def match(self, row, by_name, new):
        for film in by_name.get(row['norm'], ()):
            if not row['year'] or not film['year'] or row['year'] == film['year']:
                return film
        for name, film in new:  # A small spelling mistake, but never "Part 2" for "Part 3"
            if abs(len(name) - len(row['norm'])) <= 2 and len(name) > 4 and digits(name) == digits(row['norm']) \
                    and (not row['year'] or not film['year'] or row['year'] == film['year']) and alike(name, row['norm']) >= .88:
                return film

    async def check(self):
        waiting = await self.rows.find({}).to_list(None)
        if not waiting:
            return 0
        by_name, new, sent = {}, [], 0
        for film in self.films.shown():
            if not film['files'] or not film['getfile']:
                continue
            for name in {norm(film['title']), norm(self.films.title(film))}:
                by_name.setdefault(name, []).append(film)
                if time.time() - film['added'] < DAY:
                    new.append((name, film))
        for row in waiting:
            film = self.match(row, by_name, new)
            if not film:
                continue
            await self.rows.delete_one({'_id': row['_id']})  # First, so nobody is told twice
            if self.allowed(row['user']):
                sent += bool(await self.send(row['user'], film))
                await asyncio.sleep(.05)
        if sent:
            logger.info(f'Waiting list: {sent} people were told about a film they asked for')
        return sent
