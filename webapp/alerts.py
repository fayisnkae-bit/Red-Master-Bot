"""New film alerts: the bot messages people who turned them on when films are added to the app."""
import asyncio
import html
import logging
import time
from .parse import LANG_NAMES

logger = logging.getLogger(__name__)
MAIN = ('ml', 'ta', 'hi', 'te', 'kn', 'en')
# In the drop-down list. 'other' is all of them together.
OTHERS = ('ko', 'zh', 'ja', 'id', 'th', 'vi', 'ms', 'es', 'fr', 'de', 'it', 'ru', 'tr', 'ar', 'fa', 'ur', 'bn', 'mr', 'pa', 'gu')
CHOICES = ('all', *MAIN, 'other', *OTHERS)
HEADING = {'en': 'New Movies', 'ml': 'ആപ്പിൽ പുതിയത്', 'hi': 'ऐप में नया', 'kn': 'ಆ್ಯಪ್‌ನಲ್ಲಿ ಹೊಸದು', 'te': 'యాప్‌లో కొత్తవి'}
QUIET, LONGEST, LIST = 300, 3600, 15  # Wait until uploading stops for 5 minutes, but not more than an hour


async def choose(users, user, wanted, lang):
    """Save which languages this person wants."""
    chosen = [x for x in CHOICES if isinstance(wanted, list) and x in wanted]
    await users.update_one({'_id': user}, {'$set': {'alerts': chosen, 'lang': lang if lang in HEADING else 'en'}}, upsert=True)
    return chosen


def wants(wanted, langs):
    return 'all' in wanted or bool(set(wanted) & set(langs)) or 'other' in wanted and any(x not in MAIN for x in langs)


async def chosen(users, user):
    return (await users.find_one({'_id': user}, {'alerts': 1}) or {}).get('alerts', [])


def message(cards, lang):
    lines = []
    for card in cards[:LIST]:
        about = ', '.join(LANG_NAMES[x] for x in card['langs'] if x in LANG_NAMES)
        lines.append(f"<b>{html.escape(card['title'][:100])}</b>" + (f" ({card['year']})" if card['year'] else '') + (f' · {about}' if about else ''))
    more = f'\n+ {len(cards) - LIST}' if len(cards) > LIST else ''
    return f"🔔 <b>{HEADING.get(lang, HEADING['en'])}</b>\n\n" + '\n'.join(lines) + more


class Alerts:
    """`send(user_id, text, picture)` returns False when the person blocked the bot. `picture` is bytes, a link or None."""
    def __init__(self, films, send, allowed=lambda user: True):
        self.films, self.send, self.allowed = films, send, allowed

    async def run(self, every=60):
        while True:
            try:
                await self.check()
            except Exception:
                logger.exception('New film alerts: this round failed')
            await asyncio.sleep(every)

    async def check(self, now=None):
        now = now or time.time()
        films = self.films
        async with films.lock:
            # Films from before this feature have no `told`, so nobody is told about those.
            new = [f for f in films.shown() if f.get('told') is False and f['files'] and f['getfile']]
            added = [f['added'] for f in new]
            if not new or now - max(added) < QUIET and now - min(added) < LONGEST:
                return 0
            # Marked first: after a restart in the middle, nobody gets the same message twice.
            for film in new:
                await films._put(film, told=True)
        cards, sent = [films.card(f) for f in new], 0
        for person in await films.users.find({'alerts.0': {'$exists': True}}, {'alerts': 1, 'lang': 1}).to_list(None):
            wanted = person['alerts']
            mine = [c for c in cards if wants(wanted, c['langs'])]
            if not mine or not self.allowed(person['_id']):
                continue
            picture = None
            if len(mine) == 1:
                own = next(f for f in new if f['_id'] == mine[0]['id']).get('poster')
                picture = await films.image(own) if own else mine[0]['poster'] or None
            if await self.send(person['_id'], message(mine, person.get('lang')), picture):
                sent += 1
            else:
                await films.users.update_one({'_id': person['_id']}, {'$set': {'alerts': []}})
            await asyncio.sleep(0.05)  # Telegram allows about 30 messages a second
        logger.info(f'New film alerts: {len(cards)} films, {sent} people')
        return sent
