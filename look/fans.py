"""The Movie Fan Card: each person's name, seat, movies and level. New friends who come with a shared card raise the level."""
import logging
import unicodedata
from types import SimpleNamespace
from urllib.parse import quote
from pyrogram.errors import BadRequest
from pyrogram.types import InlineQueryResultCachedPhoto
from pymongo import ReturnDocument
from database.ia_filterdb import db
from info import APP_URL, GRP_LNK
from webapp.parse import norm
from . import draw, ui
from .files import read
from .pages import OPEN, bot_link, may_use_app
from .store import seat
from .ui import GREEN, RED, b, bold, name_of

logger = logging.getLogger(__name__)
SHARES = 'My Mysterious Card', 'My Fan Card'  # What the share button of some cards in people's chats writes in the other chat
NAMES = (('Popcorn Thief', '🍿'), ('Seat Kicker', '🦵'), ('Loud Laugher', '😂'), ('Movie Star', '😎'), ('Cinema Boss', '👑'))  # One for each level
TOP = len(NAMES)
# Telegram puts the link above these words. It sends them as plain text, so the letters themselves are bold.
INVITE = bold('🍿 MOVIE NIGHT? 🎬\n\n🎟 Your free movie card is waiting\n🔍 Write a movie name, get your file\n👆 Tap the link and press START')
TYPE = '<blockquote>✍️ Type a movie or series name here to get your file\nFor example: Tears of Steel 2012</blockquote>'  # For everyone who comes with a friend's link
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


def words(friends, news, movies=0):
    """Who the person is, what is new since the last look at the card, and what comes next."""
    now = level(friends)
    name, sign = NAMES[now - 1]
    text = '<b>🕵️ YOUR MYSTERIOUS CARD</b>\n\n'
    if news:
        first, more = name_of(SimpleNamespace(first_name=news[0])), len(news) - 1
        text += f"🎉 {first}{f' and {more} more friend' + 's' * (more > 1) if more else ''} joined with your card!\n"
        if now > level(friends - len(news)):
            text += '🔓 Secret name opened!\n'
        text += '\n'
    text += f'{sign} You are: {name}\n⭐ Level: {now} of {TOP}\n🎬 Movies: {movies}\n👥 Friends: {friends}\n\n'
    if now == TOP:
        return text + 'You are the boss of the cinema. Nobody can tell you to be quiet! 🤫'
    return text + (f'🔒 Level {now + 1} has a secret name.\nBring 1 new friend to open it! 👀\n\n'
                   '<blockquote>1. Tap Invite Your Friends\n2. Your friend opens the bot with your link\n3. You go up one level!</blockquote>')


def invite_link(number, text):
    return f"https://t.me/share/url?url={quote(bot_link(f'fan_{number}'), safe='')}&text={quote(text)}"


opening = set()


async def surprise(client, user, message):
    """The button on the start page: the card comes with confetti, and the start page goes away."""
    if user.id in opening:  # Tapped twice
        return
    opening.add(user.id)
    try:
        await show(client, user)
        try:
            await client.delete_messages(message.chat.id, message.id)
        except Exception as e:
            logger.info(f'The message before the card stays: {type(e).__name__}')
    finally:
        opening.discard(user.id)


async def show(client, user, new=False, link=''):
    """Send the card to its owner, with confetti. `new`: this person just came with a friend's card.
    `link`: the seat in the link that they opened. A friend's link also shows the movie group."""
    number = await seat(db, 'cards', user.id)
    fan = await fans.find_one_and_update({'_id': user.id}, {'$set': {'seat': number, 'news': []}}, upsert=True, return_document=ReturnDocument.BEFORE) or {}
    friends, movies = len(fan.get('friends', [])), len(fan.get('movies', []))
    card = card_name(user.first_name), f'M{number}', level(friends), movies, friends, NAMES[level(friends) - 1][0].upper()
    look = f"~{user.id}:mystery:{card}:{(ui._state['store'] or (0, 0))[1]}"
    if fan.get('file') and fan.get('look') == look:
        ui._sent[look] = fan['file']  # The card did not change, so it is not drawn and uploaded again
    # Telegram's own list of chats, and then the normal send arrow
    share = b('📤 Invite Your Friends', style=GREEN, url=invite_link(number, INVITE))
    group = [b('🎬 Join Movie Group', url=GRP_LNK)]
    if new:
        text = f'<b>Welcome, {name_of(user)}! 🎟</b>\n\nEveryone starts as a {NAMES[0][0]} {NAMES[0][1]}\nInvite a friend to get a better name! 😄\n\n{TYPE}'
        rows = [[share], group, [b(OPEN, app=APP_URL, style=RED)] if may_use_app(user.id) else []]
    else:
        text, rows = words(friends, fan.get('news', []), movies), [[share], [b('‹ Back', 'start')]]
        if link and link != str(number):
            text, rows = f'{text}\n\n{TYPE}', [[share], group, rows[-1]]
    picture = look, lambda: draw.fan(*card)

    async def put():
        # Telegram plays the confetti only for a new message, so the card never takes the place of the old one
        return (await ui.send(client, user.id, text, rows, picture, party=True)).photo
    try:
        try:
            file = await put()
        except BadRequest as e:  # Bold letters make the button's link long. The card must come also when Telegram does not take it.
            logger.warning(f'The card is sent again with a short invite: {type(e).__name__}')
            share['url'] = invite_link(number, '🕵️ Get your own free Mysterious Card')
            file = await put()
    finally:
        ui._sent.pop(look, None)
    if file:
        await fans.update_one({'_id': user.id}, {'$set': {'file': file, 'look': look}})


async def shared(query):
    """The picture of the person's card, for those cards."""
    user = query.from_user
    fan = await fans.find_one({'_id': user.id}) or {}
    if not fan.get('file'):
        return await query.answer(results=[], cache_time=0, is_personal=True, switch_pm_text='Open your card in the bot first', switch_pm_parameter='card')
    name, sign = NAMES[level(len(fan.get('friends', []))) - 1]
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
