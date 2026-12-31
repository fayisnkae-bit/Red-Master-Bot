"""What the bot does in chats: search results, missing films, sending files, and new members."""
import html
import logging
import time
from types import SimpleNamespace
from urllib.parse import quote_plus
import re
from pyrogram.enums import ChatType
from pyrogram.errors import PeerIdInvalid, UrlInvalid, UserIsBlocked
from database.ia_filterdb import Media, Media2, db
from database.users_chats_db import db as people
from info import ADMINS, APP_ADMIN, LOG_CHANNEL, MAX_B_TN, NO_RESULTS_MSG, USE_CAPTION_FILTER
from Script import script
from utils import get_poster, get_settings, get_shortlink, save_group_settings, temp
from webapp.alerts import CHOICES, MAIN, OTHERS
from webapp.parse import is_video, parse
from webapp.reports import reporter
from . import draw, fans, ui
from .files import LANGUAGES, RECENT, Results, caption, clean, film_of, full_name, read, search, under_file, you_said
from .pages import bot_link, in_group
from .store import Joins, seat
from .ui import b, mention

logger = logging.getLogger(__name__)
SOURCES = [Media.collection, Media2.collection]
JOINS = Joins(db)
DELETE_AFTER, MISSING_AFTER = 600, 120
TMDB = 'https://image.tmdb.org/t/p/'  # The film website gives only the end of a picture's address
PER_LIST = 4
NOT_YOURS = 'This list is for someone else. Write the film name to get your own.'
OLD = 'This list is old. Please write the film name again.'
POLITE = re.compile(r'\b(pl[sz]+|plea?se?|send|give|gib|need|want|bro|bruh|sir|admin|download|link|undo|kittumo|tharu(mo)?|venam|ayakku(mo)?|full (movie|film)|upload|add)\b', re.I)


def private(chat):
    return chat.type == ChatType.PRIVATE


async def setting(chat_id, name, default):
    settings = await get_settings(chat_id)
    if name not in settings:
        await save_group_settings(chat_id, name, default)
    return settings.get(name, default)


async def open_bot(query, payload, words='📥 Open The Bot'):
    """Take someone from a group to their chat with the bot."""
    try:
        await query.answer(url=bot_link(payload))
    except UrlInvalid:
        # Telegram can refuse the bot's own link here, but still accepts it on a button
        await query.answer()
        await ui.send(query._client, query.message.chat.id, f'{mention(query.from_user)}, tap the button to go on.', [[b(words, url=bot_link(payload))]])


def delete_later(client, chat_id, seconds, *message_ids):
    async def one(message_id):
        await client.delete_messages(chat_id, message_id)
    ui.later(seconds, *(lambda i=i: one(i) for i in message_ids if i))


# Pictures of films

def film_photo(film):
    """A wide picture with the film's name. It is made only once."""
    films = temp.APP
    title, year = films.title(film), film['year'] or film['info'].get('year')
    source = film.get('poster') or film['info'].get('poster') or film['info'].get('backdrop') or ''

    async def make():
        body = await films.image(source) if film.get('poster') else await ui.fetch(f"{TMDB}{'w780' if film['info'].get('poster') else 'w1280'}{source}") if source else None
        return await draw.banner(title, year, body)
    return f"film:{film['_id']}:{source}:{title}:{year}", make


def choose_photo(film, what):
    """The picture above the languages or qualities of a film. It is made only once."""
    title, year = temp.APP.title(film), film['year'] or film['info'].get('year')
    line = f'{title} · {year}' if year else title
    if not draw.can_write(line):
        return what

    async def make():
        return await draw.with_line(what, line)
    return f'{what}:{line}', make


def has_picture(film):
    return bool(film.get('poster') or film['info'].get('backdrop') or film['info'].get('poster'))


# Search results

def file_action(chat, settings, ident, file_id):
    """What a file button does. In groups it opens the bot straight away, unless the group uses Auto Send."""
    if not private(chat) and settings.get('botpm', True):
        return {'url': bot_link(f'{ident}_{file_id}')}
    return {'data': f'{ident}#{file_id}'}


async def result_rows(chat, results):
    settings = await get_settings(chat.id)
    ident = 'filep' if results.secure else 'file'
    short = {}
    if await setting(chat.id, 'is_shortlink', False):
        for f in results.on_page():
            short[f.file_id] = {'url': await get_shortlink(chat.id, bot_link(f'{ident}_{f.file_id}'))}
    return results.rows(lambda f: short.get(f.file_id) or file_action(chat, settings, ident, f.file_id), settings.get('button', True))


async def make_results(chat, key, user_id, files, **more):
    big = await setting(chat.id, 'max_btn', True)
    settings = await get_settings(chat.id)
    results = Results(key, user_id, files, secure=bool(settings.get('file_secure')), per_page=10 if big else int(MAX_B_TN),
                      group=not private(chat), **more)
    if results.film is None and temp.APP is not None and len(results.films()) == 1:
        results.film = film_of(temp.APP, results.files[0].file_id)
    if results.film is not None:
        title, year = temp.APP.title(results.film), results.film['year'] or results.film['info'].get('year')
        results.name = '' if has_picture(results.film) and draw.can_write(title) else full_name(title, year)
    elif len(results.films()) == 1 and results.files[0].clear:
        results.name = full_name(results.files[0].title, results.files[0].year)
    return RECENT.keep(key, results)


def film_files(film):
    """A film's files, the best quality first."""
    files = [read(x['id'], x['name'], x['size'], q=x['q'], langs=x['langs']) for x in film['files']] if film['getfile'] else []
    return sorted(files, key=lambda f: (f.episode, -int(f.q[:-1] if f.q else 0), ','.join(f.langs), -f.file_size))


async def imdb_text(message, text, files):
    """The group's own IMDb text and picture, for groups that turned IMDb on."""
    settings = await get_settings(message.chat.id)
    if not settings.get('imdb'):
        return '', None
    try:
        imdb = await get_poster(text, file=files[0].file_name)
        if not imdb:
            return '', None
        cap = settings['template'].format(**{**{k: imdb.get(k) for k in (
            'title', 'votes', 'aka', 'seasons', 'box_office', 'localized_title', 'kind', 'imdb_id', 'cast', 'runtime', 'countries', 'certificates',
            'languages', 'director', 'writer', 'producer', 'composer', 'cinematographer', 'music_team', 'distributors', 'release_date', 'year',
            'genres', 'poster', 'plot', 'rating', 'url')}, 'query': html.escape(text), 'message': message, 'search': html.escape(text), 'settings': settings})
        body = await ui.fetch(imdb['poster']) if imdb.get('poster') else None
        return cap[:1024], (None, body) if body else None
    except Exception:
        logger.exception('The IMDb text could not be made')
        return '', None


async def answer_search(client, message):
    """Someone wrote a film's name."""
    text, user, chat = (message.text or '').strip(), message.from_user, message.chat
    if not text or len(text) >= 100 or re.match(r'[/,!.\U0001F600-\U000E007F]', text) or not re.search(r'\w', text):
        return
    files, total = await search(SOURCES, text, USE_CAPTION_FILTER)
    if not files:
        if NO_RESULTS_MSG:
            await client.send_message(chat_id=LOG_CHANNEL, text=script.NORSLTS.format(user.id if user else 0, mention(user), html.escape(text)))
        if await setting(chat.id, 'spell_check', True):
            await not_found(client, message, text)
        return
    await send_results(client, message, files, total=total, search=text)


async def send_results(client, message, files, **more):
    chat, user = message.chat, message.from_user
    deleted = await setting(chat.id, 'auto_delete', True)
    cap, photo = await imdb_text(message, more.get('search', ''), files)
    results = await make_results(chat, f'{chat.id}-{message.id}', user.id if user else 0, files, deleted=deleted, cap=cap, **more)
    if not photo and results.film is not None and has_picture(results.film):
        photo = film_photo(results.film)
    text, rows = results.text(mention(user)), await result_rows(chat, results)
    try:
        sent = await ui.send(client, chat.id, text, rows, photo, reply_to=message.id)
    except (UserIsBlocked, PeerIdInvalid):
        raise
    except Exception:
        # Most often a picture or an IMDb text that Telegram did not accept
        logger.exception('Results are sent again without the picture')
        results.cap = ''
        sent = await ui.send(client, chat.id, results.text(mention(user)), rows, reply_to=message.id)
    if deleted:
        delete_later(client, chat.id, DELETE_AFTER, sent.id, message.id)
    return sent


def pictured(message, results):
    """Whether this list shows a picture of its film."""
    return bool(message.photo and results.film is not None and not results.cap)


async def show_results(client, query, results, back=False):
    """`back`: the languages or qualities were shown, so the film's own picture must return."""
    photo = film_photo(results.film) if back and pictured(query.message, results) else None
    await ui.edit(client, query.message, results.text(mention(query.from_user)), await result_rows(query.message.chat, results), photo)


async def show_choices(client, query, results, what):
    rows = results.language_rows() if what == 'language' else results.quality_rows()
    if results.cap:
        return await ui.edit_buttons(client, query.message, rows)
    photo = choose_photo(results.film, what) if pictured(query.message, results) else None
    await ui.edit(client, query.message, results.choose_text(mention(query.from_user), what), rows, photo)


async def film_view(client, message, user, film, back=''):
    """A film's files. With `back`, it replaces the list of films it was opened from."""
    results = await make_results(message.chat, f'{message.chat.id}-{message.id}f', user.id, film_files(film), film=film, back=back)
    text, rows = results.text(mention(user)), await result_rows(message.chat, results)
    if back.startswith('mine#'):
        rows.insert(-1, [b('✕ Remove From Saved', f"rm#{film['_id']}")])
    if back:
        await ui.edit(client, message, text, rows, film_photo(film))
    else:
        await ui.send(client, message.chat.id, text, rows, film_photo(film) if has_picture(film) else None)


async def find_state(client, query, key, kind):
    """The search a button belongs to. After a restart, it is made again from the person's own message."""
    state = RECENT.get(key)
    asked = query.message.reply_to_message if query.message else None
    if state is None and asked and asked.text and asked.from_user and f'{asked.chat.id}-{asked.id}' == key:
        files, total = await search(SOURCES, asked.text, USE_CAPTION_FILTER) if kind is Results else ([], 0)
        if files:
            state = await make_results(asked.chat, key, asked.from_user.id, files, total=total, search=asked.text,
                                       deleted=await setting(asked.chat.id, 'auto_delete', True))
        elif kind is not Results:
            state = ask_state(key, asked.from_user, asked.text)
    if not isinstance(state, kind):
        await query.answer(OLD, show_alert=True)
        return None
    return state


# Films the bot does not have

class Asked(SimpleNamespace):
    """A film someone wrote that was not found: key, user, title, year."""


def ask_state(key, user, text):
    got = parse(clean(POLITE.sub(' ', text)))
    title = re.sub(r'\s+(movies?|films?)$', '', got['title'], flags=re.I) or clean(text)
    title = ' '.join(w[:1].upper() + w[1:] for w in title.split())
    return RECENT.keep(key, Asked(key=key, user=user.id if user else 0, title=title[:80], year=got['year'], text=text, at=time.time()))


async def not_found(client, message, text, said=''):
    asked, films = ask_state(f'{message.chat.id}-{message.id}', message.from_user, text), temp.APP
    # In a group, a long sentence with no film in it is people talking
    talking = not private(message.chat) and len(text.split()) > 8 and not asked.year
    cards = [c for c in films.search(asked.title)['films'] if c['ready']][:4] if films is not None else []
    if not cards:
        return None if talking else await not_here(client, message.chat, message.from_user, asked, message.id, said)
    rows = [[b(full_name(c['title'], c['year']) + (' · ' + ', '.join(LANGUAGES[x] for x in c['langs'][:3]) if c['langs'] else ''),
               f"sg#{asked.key}#{c['id']}")] for c in cards]
    sent = await ui.send(client, message.chat.id, you_said(said) + f'🔍 <b>No film named “{html.escape(asked.title)}”</b>\nDid you mean one of these, {mention(message.from_user)}?',
                         rows + [[b('✕ None Of These', f'sg#{asked.key}#')]], reply_to=message.id)
    await tidy(client, message.chat, sent.id, message.id)
    return sent


async def tidy(client, chat, sent_id, asked_id=None):
    if not private(chat) and await setting(chat.id, 'auto_delete', True):
        delete_later(client, chat.id, MISSING_AFTER, sent_id, asked_id)


async def missing_view(asked, who, mine):
    count = await temp.WAITS.count(asked.title, asked.year) if temp.WAITS else 0
    text = f'{who}, I {"will" if mine else "can"} message you when it is added.' if temp.WAITS else f'{who}, this film is not here yet.'
    if count:
        text += f"\n👥 {count} {'person is' if count == 1 else 'people are'} waiting for this film"
    tell = [b('✅ I Will Message You', f'wait#{asked.key}') if mine else b('🔔 Tell Me When Added', f'wait#{asked.key}')]
    return text, [[b('🔍 Check Spelling', url=f'https://www.google.com/search?q={quote_plus(asked.text + " movie")}')],
                  tell if temp.WAITS else [], [b('✕ Close', f'shut#{asked.key}')]]


async def missing_photo(asked, mine):
    line, name = asked.title + (f' · {asked.year}' if asked.year else ''), 'waiting' if mine else 'missing'
    return (None, await draw.with_line(name, line)) if draw.can_write(line) else name


def name_first(asked, text):
    """The film's name above the text, for names our pictures can't show."""
    return f'🔍 <b>{html.escape(full_name(asked.title, asked.year))}</b> is not here yet.\n{text}'


async def not_here(client, chat, user, asked, reply_to=None, said=''):
    mine = bool(user and temp.WAITS and await temp.WAITS.has(user.id, asked.title, asked.year))
    text, rows = await missing_view(asked, mention(user), mine)
    if not draw.can_write(asked.title):
        text = name_first(asked, text)
    sent = await ui.send(client, chat.id, you_said(said) + text, rows, await missing_photo(asked, mine), reply_to=reply_to)
    await tidy(client, chat, sent.id)
    return sent


async def tell_later(client, chat_id, user, asked):
    """Put someone on the waiting list, and say so in their chat with the bot."""
    ok = await temp.WAITS.add(user.id, asked.title, asked.year)
    name = html.escape(full_name(asked.title, asked.year))
    await ui.send(client, chat_id, f'🔔 I will message you when <b>{name}</b> is added.' if ok else
                  'You are waiting for 20 films already. Remove one in My alerts first.', [[b('🔔 My Alerts', 'al')]])


def wait_sender(client):
    async def send(user_id, film):
        name = html.escape(full_name(temp.APP.title(film), film['year'] or film['info'].get('year')))
        try:
            await ui.send(client, user_id, f'<b>🔔 {name} is here!</b>\nYou asked me to tell you.', [[b('📥 Get The Movie', f"film#{film['_id']}")]])
            return True
        except Exception as e:
            logger.info(f'Someone on the waiting list could not be told: {type(e).__name__}')
            return False
    return send


# Files

async def send_file(client, user_id, file, secure=False, joined=None, said='', party=True):
    """Send one film file with its text and buttons. `file` needs file_id, file_name, file_size and caption. `party`: with confetti."""
    films = temp.APP
    saved = False
    if films is not None:
        film = film_of(films, file.file_id)
        saved = bool(film) and film['_id'] in await films.saved(user_id)
    video = is_video(file.file_name, getattr(file, 'mime_type', None), getattr(file, 'file_type', None))
    rows, text = under_file(file.file_id, films, saved), caption(file.file_name, file.file_size, file.caption, video, joined, said)
    if party and video and text.get('parse_mode'):
        try:
            sent = await ui.send_party(user_id, file.file_id, text['caption'], rows, secure)
            ui.soon(fans.took(user_id, file))
            return sent
        except ui.Refused as e:
            logger.info(f'The file goes without confetti: {e}')
    sent = await client.send_cached_media(chat_id=user_id, file_id=file.file_id, protect_content=secure, reply_markup=ui.plain(rows), **text)
    if video:
        ui.soon(fans.took(user_id, file))
    return sent


# Lists of films in the private chat

async def film_list(kind, user, page=0, lang=''):
    """(picture, text, buttons) for the new films, for the films this person saved, or to choose films to save (`add`)."""
    films = temp.APP
    everything = [f for f in films.shown() if f['files'] and f['getfile']]
    saved = await films.saved(user.id) if kind in ('mine', 'add') else []
    if kind == 'mine':
        everything = [f for f in everything if f['_id'] in saved]
    else:  # These lists are for movies. Series are found by their name.
        everything = [f for f in everything if not f.get('series')]
    langs = [x for x in LANGUAGES if any(x in films.langs(f) for f in everything)]
    chosen = [f for f in everything if not lang or lang in films.langs(f)]
    pages = max(1, -(-len(chosen) // PER_LIST))
    page = min(max(page, 0), pages - 1)
    shown = chosen[page * PER_LIST:(page + 1) * PER_LIST]
    if kind == 'mine':
        title, empty = '📁 My Saved Movies', 'You have no saved movies yet.\nTap “➕ Save Movies” and choose the movies you like.'
    elif kind == 'add':
        title, empty = '➕ Save Movies', 'There are no movies here yet.'
    else:
        title = '🆕 New This Week' if shown and time.time() - shown[0]['added'] < 7 * 24 * 3600 else '🆕 New Movies'
        empty = 'There are no films here yet.'
    lines = []
    for n, f in enumerate(shown, 1):
        card = films.card(f)
        about = ', '.join(LANGUAGES[x] for x in card['langs'] if x in LANGUAGES)
        lines.append(f"{'✅ ' if kind == 'add' and f['_id'] in saved else ''}<b>{n}.</b> {html.escape(full_name(card['title'][:80], card['year']))}" + (f' · {about}' if about else ''))
    hint = 'Tap a number to save the movie. Tap it again to remove it.' if kind == 'add' else 'Tap a number to get the movie.' if kind == 'mine' else 'Tap a number to see the film.'
    text = f"{ui.bold(title)}{f' · {LANGUAGES[lang]}' if lang else ''}\n\n" + ('\n'.join(lines) + f'\n\n{hint}' if lines else empty)
    move = [b('‹ Back', f'{kind}#{page - 1}#{lang}')] if page else []
    if kind == 'new' and len(langs) > 1:
        move.append(b('🌐 Language', f'nl#{lang}'))
    if page < pages - 1:
        move.append(b('Next Page ›', f'{kind}#{page + 1}#{lang}'))
    if kind == 'add':
        numbers = [b(f"✅ {n}" if f['_id'] in saved else str(n), f"sv#{f['_id']}#{page}") for n, f in enumerate(shown, 1)]
    else:
        ident = 'filep' if kind == 'mine' and (await get_settings(user.id)).get('file_secure') else 'file'
        # A saved movie with one file has nothing to choose, so its number is the file's own button.
        numbers = [b(str(n), f"{ident}#{f['files'][0]['id']}" if kind == 'mine' and len(f['files']) == 1 else f"film#{f['_id']}#{kind}#{page}#{lang}")
                   for n, f in enumerate(shown, 1)]
    more = {'mine': [b('➕ Save Movies', 'add#0#')], 'add': [b('📁 My Saved Movies', 'mine#0#')]}.get(kind, [])
    return 'new' if kind == 'new' else 'list', text, [numbers, move, more, [b('🏠 Home', 'start')]]


def new_languages(now):
    films = temp.APP
    langs = [x for x in LANGUAGES if any(x in films.langs(f) for f in films.shown() if f['files'] and f['getfile'] and not f.get('series'))]
    buttons = [b(('✅ ' if x == now else '') + LANGUAGES[x], f'new#0#{x}') for x in langs]
    return [[b(('' if now else '✅ ') + 'All Languages', 'new#0#')], *(buttons[i:i + 2] for i in range(0, len(buttons), 2)),
            [b('‹ Back', f'new#0#{now}')]]


async def alerts_page(user):
    films = temp.APP
    on = (await films.users.find_one({'_id': user.id}) or {}).get('alerts', [])
    some = [x for x in OTHERS if x in on]
    choices = [b(('✅ ' if x in on else '') + LANGUAGES[x], f'al#{x}') for x in MAIN]
    rows = [[b(('✅ ' if 'all' in on else '') + 'All New Movies', 'al#all')],
            *(choices[i:i + 2] for i in range(0, len(choices), 2)),
            [b(('✅ ' if 'other' in on or some else '') + 'Other Languages' + (f' · {len(some)}' if some else '') + ' ▾', 'al#more')]]
    text = ui.bold('🔔 MY ALERTS\n\nNever miss a new movie! 🍿\nI message you here when one is added.\n\n'
                   '<blockquote>👇 Tap a language to turn it on or off.\n✅ means it is on.</blockquote>')
    waiting = await temp.WAITS.of(user.id) if temp.WAITS else []
    if waiting:
        text += ui.bold('\n⏳ Movies you wait for\nTap one to stop waiting for it.')
        rows += [[b(f"✕ {full_name(w['title'], w['year'])}", f"wx#{w['film']}")] for w in waiting]
    return 'alerts', text, rows + [[b('📁 My Saved Movies', 'mine#0#')], [b('🏠 Home', 'start')]]


async def other_alerts(user):
    """The list that opens under "Other Languages"."""
    on = (await temp.APP.users.find_one({'_id': user.id}) or {}).get('alerts', [])
    choices = [b(('✅ ' if x in on else '') + LANGUAGES[x], f'al#{x}') for x in OTHERS]
    text = ui.bold('🔔 OTHER LANGUAGES\n\nI message you here when a new movie is added in your language.\n\n'
                   '<blockquote>👇 Tap a language to turn it on or off.\n✅ means it is on.</blockquote>')
    return 'alerts', text, [[b(('✅ ' if 'other' in on else '') + 'All Other Languages', 'al#other')],
                            *(choices[i:i + 2] for i in range(0, len(choices), 2)), [b('‹ Back', 'al')]]


async def change_alert(user, choice):
    films = temp.APP
    on = set((await films.users.find_one({'_id': user.id}) or {}).get('alerts', [])) ^ {choice}
    if choice in on:
        on = {'all'} if choice == 'all' else on - {'all'} - ({*OTHERS} if choice == 'other' else {'other'} if choice in OTHERS else set())
    await films.users.update_one({'_id': user.id}, {'$set': {'alerts': [x for x in CHOICES if x in on]}}, upsert=True)


# New members

async def welcome(client, message):
    """A ticket for each new member, with their own seat number."""
    chat, people_in = message.chat, [u for u in message.new_chat_members if not u.is_bot]
    before = temp.MELCOW.pop(chat.id, [])
    sent = []
    for user in people_in:
        try:
            number = await seat(db, chat.id, user.id)
            if len(sent) >= 5:  # Many people added at once: everyone gets a seat, but the group is not flooded
                continue
            text, rows = in_group(user)
            sent.append((await ui.send(client, chat.id, text, rows, (None, await draw.ticket(number)))).id)
        except Exception:
            logger.exception('A new member could not be welcomed')
    if not sent:
        temp.MELCOW[chat.id] = before
        return
    temp.MELCOW[chat.id] = sent
    for old in before:
        try:
            await client.delete_messages(chat.id, old)
        except Exception:
            pass
    if await setting(chat.id, 'auto_delete', True):
        delete_later(client, chat.id, DELETE_AFTER, *sent)


# Problems people report

def report(client):
    return temp.REPORT or reporter(client, db.app_settings, ADMINS, APP_ADMIN, LOG_CHANNEL)


async def knows_bot(user_id):
    """Whether this person started the bot. The bot can't write to others."""
    return bool(await people.is_user_exist(user_id))
