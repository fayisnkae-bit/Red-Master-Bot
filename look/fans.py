"""The Movie Fan Card: each person's name, seat, movies and level. New friends who come with a shared card raise the level."""
import logging
import unicodedata
from types import SimpleNamespace
from urllib.parse import quote
from pyrogram.types import InlineQueryResultCachedPhoto
from pymongo import ReturnDocument
from database.ia_filterdb import db
from info import APP_URL, GRP_LNK
from webapp.parse import norm
from . import draw, ui
from .files import read
from .pages import OPEN, bot_link, may_use_app
from .store import seat
from .ui import GREEN, RED, b, name_of

logger = logging.getLogger(__name__)
SHARE = 'My Mysterious Card'  # What the share button writes after the bot's name in the other chat
SHARES = SHARE, 'My Fan Card'  # Older cards write the older name
NAMES = (('Popcorn Thief', '🍿'), ('Seat Kicker', '🦵'), ('Loud Laugher', '😂'), ('Movie Star', '😎'), ('Cinema Boss', '👑'))  # One for each level
TOP = len(NAMES)
TITLE = '<b>🕵️ YOUR MYSTERIOUS CARD</b>\n\n'
fans = db.bot_fans


def level(friends):
    return min(TOP, 1 + friends)


def card_name(name):
    """The name in letters that the card's font has. Other names become MOVIE FAN."""
    name = ''.join(x for x in unicodedata.normalize('NFKC', name or '') if draw.can_write(x))
    name = ' '.join(name.split()).upper()
    return name[:24].strip() if any(x.isalnum() for x in name) else 'MOVIE FAN'


async def took(user_id, file):
    """Remember that this person got this movie. Two files of one movie count once."""
    found = read('', file.file_name, file.file_size, getattr(file, 'caption', None))
    if found.clear:
        await fans.update_one({'_id': user_id}, {'$addToSet': {'movies': f"{norm(found.title)[:40]}{found.year or ''}"}}, upsert=True)


async def invited(user, code):
    """A new person came with someone's card. They count once, for one friend only."""
    if not (code.isdecimal() and len(code) < 10):
        return
    friend = await fans.find_one({'seat': int(code)})
    if not friend or friend['_id'] == user.id or await fans.find_one({'_id': user.id}):
        return
    await fans.update_one({'_id': user.id}, {'$set': {'from': friend['_id']}}, upsert=True)
    await fans.update_one({'_id': friend['_id'], 'friends': {'$ne': user.id}}, {'$push': {'friends': user.id, 'news': (user.first_name or 'A friend')[:64]}})


async def can_share():
    """Whether the bot may put a card into other chats. The owner turns this on in BotFather, as Inline Mode."""
    if not ui._state.get('inline'):  # While it is off, look again each time, so that turning it on needs no restart
        try:
            ui._state['inline'] = bool((await ui._call('getMe', {})).get('supports_inline_queries'))
            logger.info(f"Fan cards are shared {'as a picture' if ui._state['inline'] else 'as a link, because Inline Mode is off'}")
        except ui.Refused:
            return False
    return ui._state['inline']


def joined(news):
    first, more = name_of(SimpleNamespace(first_name=news[0])), len(news) - 1
    return f"🎉 {first}{f' and {more} more friend' + 's' * (more > 1) if more else ''} joined with your card!\n"


def words(friends, news, movies=0):
    """Who the person is, what is new since the last look at the card, and what comes next."""
    now = level(friends)
    name, sign = NAMES[now - 1]
    text = TITLE
    if news:
        text += joined(news) + ('🔓 Secret name opened!\n' if now > level(friends - len(news)) else '') + '\n'
    text += f'{sign} You are: {name}\n⭐ Level: {now} of {TOP}\n🎬 Movies: {movies}\n👥 Friends: {friends}\n\n'
    if now == TOP:
        return text + 'You are the boss of the cinema. Nobody can tell you to be quiet! 🤫'
    return text + (f'🔒 Level {now + 1} has a secret name.\nBring 1 new friend to open it! 👀\n\n'
                   '<blockquote>1. Tap Share My Card\n2. Your friend opens the bot with it\n3. You go up one level!</blockquote>')


async def show(client, user, new=False, message=None):
    """The card, in place of `message` or as a new message. The first time, and when there is a new name, it is closed.
    `new`: this person just came with a friend's card."""
    number = await seat(db, 'cards', user.id)
    fan = await fans.find_one_and_update({'_id': user.id}, {'$set': {'seat': number}}, upsert=True, return_document=ReturnDocument.AFTER)
    friends, news = len(fan.get('friends', [])), fan.get('news', [])
    if fan.get('seen', 0) >= level(friends):
        return await _open(client, user, fan, message)
    if not fan.get('seen'):
        # The same picture for everyone, so it comes at once
        picture = 'card-closed', lambda: draw.fan('WHO ARE YOU?', '?', '?', '?', '?', 'TAP TO OPEN')
        text = (f'<b>Welcome, {name_of(user)}! 👋</b>\n\n' if new else '') + TITLE + (
            'Shh… 🤫 Your card is closed.\nInside is your secret movie name.\n\nSome names are cool.\nSome names are… not so cool 😂\n\nAre you ready?')
        button = '🎁 Open My Card'
    else:
        card = card_name(user.first_name), f'M{number}', '?', len(fan.get('movies', [])), friends, 'NEW SECRET NAME'
        picture = None, lambda: draw.fan(*card)
        text = TITLE + (joined(news) if news else '') + '🔓 You have a new secret name.\n\nDo you want to see it? 👀'
        button = '🎁 Open My New Name'
    rows = [[b(button, 'opencard#new' if new else 'opencard#', style=GREEN)], [b('‹ Back', 'start')]]
    if message:
        await ui.edit(client, message, text, rows, picture)
    else:
        await ui.send(client, user.id, text, rows, picture)


opening = set()


async def open_closed(client, user, message, new=False):
    """The surprise: the open card comes with confetti, and the closed one goes away."""
    if user.id in opening:  # Tapped twice
        return
    opening.add(user.id)
    try:
        fan = await fans.find_one({'_id': user.id}) or {}
        if not fan.get('seat') or fan.get('seen', 0) >= level(len(fan.get('friends', []))):  # An older closed card
            return await show(client, user, message=message)
        await _open(client, user, fan, new=new, party=True)
        try:
            await client.delete_messages(message.chat.id, message.id)
        except Exception as e:
            logger.info(f'A closed card stays: {type(e).__name__}')
    finally:
        opening.discard(user.id)


async def _open(client, user, fan, message=None, new=False, party=False):
    number, friends, movies, news = fan['seat'], len(fan.get('friends', [])), len(fan.get('movies', [])), fan.get('news', [])
    card = card_name(user.first_name), f'M{number}', level(friends), movies, friends, NAMES[level(friends) - 1][0].upper()
    look = f"~{user.id}:{card}:{(ui._state['store'] or (0, 0))[1]}"
    if fan.get('file') and fan.get('look') == look:
        ui._sent[look] = fan['file']  # The card did not change, so it is not drawn and uploaded again
    if await can_share():
        share = b('📤 Share My Card', share=SHARE, style=GREEN)
    else:
        share = b('📤 Share My Card', style=GREEN, url=f"https://t.me/share/url?url={quote(bot_link(f'fan_{number}'), safe='')}&text={quote('🕵️ Get your own free Mysterious Card')}")
    if new:
        text = (f'<b>Welcome, {name_of(user)}! 🎟</b>\n\nEveryone starts as a {NAMES[0][0]} {NAMES[0][1]}\n'
                'Share your card to get a better name! 😄\n\n✍️ Now write a movie name.')
        rows = [[share], [b('🎬 Join Movie Group', url=GRP_LNK)], [b(OPEN, app=APP_URL, style=RED)] if may_use_app(user.id) else []]
    else:
        text, rows = words(friends, news, movies), [[share], [b('‹ Back', 'start')]]
    picture = look, lambda: draw.fan(*card)
    try:
        file = await ui.edit(client, message, text, rows, picture) if message else (await ui.send(client, user.id, text, rows, picture, party=party)).photo
    finally:
        ui._sent.pop(look, None)
    # Friends who joined in the meantime stay in the news
    await fans.update_one({'_id': user.id}, {'$set': {'seen': level(friends), **({'file': file, 'look': look} if file else {})}, '$pull': {'news': {'$in': news}}})


async def shared(query):
    """The person's card for the chat they chose."""
    user = query.from_user
    fan = await fans.find_one({'_id': user.id}) or {}
    if not fan.get('file'):
        return await query.answer(results=[], cache_time=0, is_personal=True, switch_pm_text='Open your card in the bot first', switch_pm_parameter='card')
    name, sign = NAMES[(fan.get('seen') or 1) - 1]  # Not a name that they did not open yet
    text = ui.strong(f'{sign} {name_of(user)} is a {name}!\nWhat are you? Tap and see 👀\n\nGet your free card and join our movie group.')
    rows = [[b('🎟 Get Your Own Card', url=bot_link(f"fan_{fan['seat']}"), style=GREEN)], [b('🎬 Join Movie Group', url=GRP_LNK)]]
    try:
        await ui._call('answerInlineQuery', {'inline_query_id': str(query.id), 'cache_time': 0, 'is_personal': True, 'results': [
            {'type': 'photo', 'id': 'card', 'photo_file_id': fan['file'], 'title': '🕵️ My Mysterious Card', 'caption': text, 'parse_mode': 'HTML',
             'reply_markup': {'inline_keyboard': [[{**x, 'style': ui.colour(x)} for x in row] for row in rows]}}]})
    except ui.Refused as e:
        logger.warning(f'A coloured fan card was not shared ({e}). Sharing a plain one.')
        await query.answer(results=[InlineQueryResultCachedPhoto(photo_file_id=fan['file'], id='card', caption=text, parse_mode=ui.ParseMode.HTML, reply_markup=ui.plain(rows))],
                           cache_time=0, is_personal=True)
