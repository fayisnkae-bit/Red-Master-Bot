"""Messages with coloured buttons.

Pyrogram is older than Telegram's coloured buttons, so these messages go through Telegram's HTTP Bot API.
If that fails, Pyrogram sends the same message with plain buttons.
"""
import asyncio
import html
import io
import json
import logging
import re
import time
import zlib
from pathlib import Path
from types import SimpleNamespace
import aiohttp
from pyrogram import raw
from pyrogram.enums import ParseMode
from pyrogram.errors import MessageNotModified
from pyrogram.file_id import FileId, FileType
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, WebAppInfo
from info import BOT_TOKEN

logger = logging.getLogger(__name__)
API = 'https://api.telegram.org'
PICTURES = Path(__file__).resolve().parent.parent / 'pictures'
BLUE, GREEN, RED = 'primary', 'success', 'danger'
# Words that begin a green or red button. Every other button is blue.
GREENS = ('✅', '🟢', '➕', '📥', '🤖', '🎞 Quality', '🌐', '📁 My Saved', '🔔 My Alerts', '🔔 Tell Me', '💬 Contact')
REDS = ('‹ Back', '✕', '⚑', '🗑 Delete')
_sent = {}  # Picture name -> Telegram's file id, so each picture is uploaded once
_state = {'session': None, 'off_until': 0, 'store': None, 'no_party': False}
CONFETTI = '5046509860389126442'  # Telegram's own number for its 🎉 effect
KEEP_OPEN = 25  # Seconds between small calls that keep the connection to Telegram open


class Refused(Exception):
    pass


def b(text, data=None, url=None, app=None, style=None, share=None):
    """One button: `data` for the bot, `url` for a link, `app` for the film app, `share` to write in another chat. Without `style`, its words choose the colour."""
    button = {'text': text}
    if style:
        button['style'] = style
    if url:
        button['url'] = url
    elif app:
        button['web_app'] = {'url': app}
    elif share:
        button['switch_inline_query'] = share
    else:
        button['callback_data'] = data
    return button


def name_of(user):
    return html.escape((getattr(user, 'first_name', None) or 'friend')[:64])


def mention(user):
    return f'<a href="tg://user?id={user.id}">{name_of(user)}</a>' if user else 'you'


def plain(rows):
    """The same buttons for Pyrogram, without colours."""
    rows = [[InlineKeyboardButton(x['text'], callback_data=x.get('callback_data'), url=x.get('url'), switch_inline_query=x.get('switch_inline_query'),
                                  web_app=WebAppInfo(url=x['web_app']['url']) if 'web_app' in x else None) for x in row]
            for row in rows or [] if row]
    return InlineKeyboardMarkup(rows) if rows else None


def colour(button, place=0):
    """Green for the main action and what is on, red for going back and what is off, blue for the rest."""
    text = button['text']
    if button.get('style'):
        return button['style']
    if text.startswith(REDS):
        return RED
    if button.get('callback_data', '').startswith('setgs#'):  # Group settings: the name, then its value
        return GREEN if place else BLUE
    return GREEN if text.startswith(GREENS) else BLUE


def _keyboard(rows):
    return json.dumps({'inline_keyboard': [[{**x, 'style': colour(x, n)} for n, x in enumerate(row)] for row in rows or [] if row]})


def bold(text):
    """Heavy letters of their own, for titles and for places where Telegram has no bold text, like the menu.
    Tags, &codes;, @names and /commands stay as they are, so that they keep working."""
    def heavy(part):
        return ''.join(chr(0x1D5D4 + ord(x) - 65) if 'A' <= x <= 'Z' else chr(0x1D5EE + ord(x) - 97) if 'a' <= x <= 'z' else
                       chr(0x1D7EC + ord(x) - 48) if '0' <= x <= '9' else x for x in part)
    return ''.join(part if n % 2 else heavy(part) for n, part in enumerate(re.split(r'(<[^<>]+>|&#?\w+;|@\w+|/\w+)', text)))


def strong(text):
    """The bot writes in bold. Words in <code> stay as they are: Telegram does not mix the two."""
    out, code = [], 0
    for part in re.split(r'(<[^<>]+>)', text or ''):
        tag = re.match(r'<(/?)(\w+)', part)
        if tag and tag[2] in ('b', 'strong'):
            continue
        if tag and tag[2] in ('code', 'pre'):
            code += -1 if tag[1] else 1
        if tag or code or not part.strip():
            out.append(part)
        elif out and out[-1].endswith('</b>'):
            out[-1] = out[-1][:-4] + part + '</b>'
        else:
            words = part.strip()
            before, after = part.split(words, 1)
            out.append(f'{before}<b>{words}</b>{after}')
    return ''.join(out)


def write_strong(parser):
    """The same for messages that Pyrogram sends."""
    parse = parser.parse

    async def strong_parse(text, mode=None):
        found = await parse(text, mode)
        size = len(found['message'].encode('utf-16-le')) // 2
        others = [x for x in found['entities'] or [] if not isinstance(x, raw.types.MessageEntityBold)]
        code = sorted((x.offset, x.offset + x.length) for x in others if isinstance(x, (raw.types.MessageEntityCode, raw.types.MessageEntityPre)))
        at, bold = 0, []
        for start, end in [*code, (size, size)]:
            if start > at:
                bold.append(raw.types.MessageEntityBold(offset=at, length=start - at))
            at = max(at, end)
        return {'message': found['message'], 'entities': sorted(others + bold, key=lambda x: x.offset) or None}
    parser.parse = strong_parse


def from_plain(markup):
    """Pyrogram's buttons in the Bot API's form, or None if there is one this does not know."""
    rows = []
    for row in getattr(markup, 'inline_keyboard', None) or []:
        rows.append([])
        for x in row:
            button = {'text': x.text}
            if x.url:
                button['url'] = x.url
            elif isinstance(x.callback_data, str):
                button['callback_data'] = x.callback_data
            elif x.web_app:
                button['web_app'] = {'url': x.web_app.url}
            elif x.switch_inline_query is not None:
                button['switch_inline_query'] = x.switch_inline_query
            elif x.switch_inline_query_current_chat is not None:
                button['switch_inline_query_current_chat'] = x.switch_inline_query_current_chat
            else:
                return None
            rows[-1].append(button)
    return rows


class Coloured:
    """Put before Pyrogram's Client: the buttons of messages that Pyrogram sends get their colours right after."""
    async def _colour(self, sent, markup):
        rows = from_plain(markup)
        if rows and getattr(sent, 'chat', None):
            try:
                await _call('editMessageReplyMarkup', {'chat_id': str(sent.chat.id), 'message_id': str(sent.id), 'reply_markup': _keyboard(rows)})
            except Refused as e:
                logger.info(f'Buttons stay plain: {e}')
        return sent


def _then_colour(name):
    async def method(self, *args, **more):
        return await self._colour(await getattr(super(Coloured, self), name)(*args, **more), more.get('reply_markup'))
    method.__name__ = name
    return method


for _name in ('send_message', 'send_photo', 'send_cached_media', 'edit_message_text', 'edit_message_caption', 'edit_message_media', 'edit_message_reply_markup'):
    setattr(Coloured, _name, _then_colour(_name))


def _picture(photo):
    """(name, source). `photo` is a name in pictures/, or (name or None, bytes or a function that makes them)."""
    if isinstance(photo, tuple):
        return photo
    return photo, PICTURES / f'{photo}.jpg'


def _form(fields, photo, part='photo'):
    form = aiohttp.FormData()
    for key, value in fields.items():
        form.add_field(key, value if isinstance(value, str) else json.dumps(value))
    if photo is not None:
        form.add_field(part, photo, filename='photo.jpg', content_type='image/jpeg')
    return form


async def _call(method, fields, photo=None, part='photo', small=False):
    """`small`: when Telegram does not answer this one, the coloured messages are not paused."""
    if time.time() < _state['off_until']:
        raise Refused('off for a minute')
    if _state['session'] is None or _state['session'].closed:
        # Telegram is far away, so a new connection takes long. Open ones are kept.
        _state['session'] = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20, connect=5),
                                                  connector=aiohttp.TCPConnector(keepalive_timeout=KEEP_OPEN * 3, ttl_dns_cache=600))
    began = time.monotonic()
    # Errors are logged by name only: their text can hold the address, and the address holds the bot's token.
    for again in (True, False):
        try:
            async with _state['session'].post(f'{API}/bot{BOT_TOKEN}/{method}', data=_form(fields, photo, part)) as response:
                answer = await response.json(content_type=None)
            break
        except aiohttp.ServerDisconnectedError:  # Telegram closed a connection that was open for long
            if not again:
                raise Refused('ServerDisconnectedError') from None
        except Exception as e:
            if not small:
                _state['off_until'] = time.time() + 60
            raise Refused(type(e).__name__) from None
    if method != 'getMe':
        logger.info(f"{method}{' with a new picture' if photo else ''} took {time.monotonic() - began:.2f} s")
    if not isinstance(answer, dict) or not answer.get('ok'):
        raise Refused(str((answer or {}).get('description', 'no answer')) if isinstance(answer, dict) else 'no answer')
    return answer['result']


async def _with_picture(method, fields, photo, media=None):
    name, source = _picture(photo)
    known = _sent.get(name) if name else None
    for file_id in ([known, None] if known else [None]):
        body = None if file_id else await _bytes(source)
        value = file_id or 'attach://photo'
        extra = {'media': {**media, 'type': 'photo', 'media': value}} if media else ({'photo': file_id} if file_id else {})
        try:
            result = await _call(method, {**fields, **extra}, body)
        except Refused as e:
            if file_id and 'file' in str(e):
                _sent.pop(name, None)
                if not name.startswith('~'):
                    _save(name, None)
                continue
            raise
        if name and isinstance(result, dict) and result.get('photo') and not file_id:
            _sent[name] = result['photo'][-1]['file_id']
            if not name.startswith('~'):  # Pictures of one person are remembered with that person
                _save(name, _sent[name])
        return result


async def _bytes(source):
    return source if isinstance(source, bytes) else source.read_bytes() if isinstance(source, Path) else await source()


async def _for_pyrogram(photo):
    """Always the picture itself: Pyrogram cannot read the file ids in `_sent` that Telegram gave for coloured messages."""
    _, source = _picture(photo)
    source = io.BytesIO(await _bytes(source))
    source.name = 'photo.jpg'
    return source


async def send(client, chat_id, text, rows=None, photo=None, reply_to=None, party=False):
    """Send a message. `party`: with confetti, only in a person's own chat with the bot. The answer has `id`, `chat_id` and `photo`, Telegram's id of the picture. Errors such as UserIsBlocked come from Pyrogram."""
    fields = {'chat_id': str(chat_id), 'parse_mode': 'HTML', 'reply_markup': _keyboard(rows)}
    if reply_to:
        fields['reply_parameters'] = {'message_id': reply_to, 'allow_sending_without_reply': True}
    text = strong(text)
    if party and not _state['no_party']:
        fields['message_effect_id'] = CONFETTI
    try:
        if photo:
            try:
                result = await _with_picture('sendPhoto', {**fields, 'caption': text}, photo)
            except Refused as e:
                if 'message_effect_id' not in fields or 'effect' not in str(e).lower():
                    raise
                _state['no_party'] = True
                del fields['message_effect_id']
                result = await _with_picture('sendPhoto', {**fields, 'caption': text}, photo)
        else:
            result = await _call('sendMessage', {**fields, 'text': text, 'link_preview_options': {'is_disabled': True}})
        return SimpleNamespace(id=result['message_id'], chat_id=chat_id, photo=result['photo'][-1]['file_id'] if result.get('photo') else None)
    except Refused as e:
        logger.warning(f'Coloured buttons were not sent ({e}). Sending plain ones.')
    more = {'parse_mode': ParseMode.HTML, 'reply_markup': plain(rows), 'reply_to_message_id': reply_to}
    if photo:
        sent = await client.send_photo(chat_id=chat_id, photo=await _for_pyrogram(photo), caption=text, **more)
    else:
        sent = await client.send_message(chat_id=chat_id, text=text, disable_web_page_preview=True, **more)
    return SimpleNamespace(id=sent.id, chat_id=chat_id, photo=getattr(getattr(sent, 'photo', None), 'file_id', None))


async def send_party(chat_id, file_id, caption, rows, secure=False):
    """Send a film file with Telegram's confetti over the whole screen. Only for a person's chat with the bot.
    Raises Refused when that is not possible. Then the file is sent the usual way, without confetti."""
    if _state['no_party']:
        raise Refused('Telegram did not accept the confetti before')
    try:
        kind = {FileType.DOCUMENT: 'Document', FileType.VIDEO: 'Video', FileType.AUDIO: 'Audio'}[FileId.decode(file_id).file_type]
    except Exception:
        raise Refused('not a film file') from None
    fields = {'chat_id': str(chat_id), kind.lower(): file_id, 'caption': strong(caption), 'parse_mode': 'HTML', 'reply_markup': _keyboard(rows),
              'protect_content': bool(secure), 'message_effect_id': CONFETTI}
    try:
        result = await _call(f'send{kind}', fields)
    except Refused as e:
        if 'effect' in str(e).lower():
            _state['no_party'] = True  # Do not ask again before the next restart
        raise
    return SimpleNamespace(id=result['message_id'], chat_id=chat_id)


async def edit(client, message, text, rows=None, photo=None):
    """Change a message the bot sent. `photo` replaces its picture; without it, the picture stays.
    The answer is Telegram's id of a new picture, if there is one."""
    chat_id = message.chat.id
    has_picture = bool(getattr(message, 'photo', None))
    if photo and not has_picture and not getattr(message, 'text', None):
        return (await send(client, chat_id, text, rows, photo)).photo  # Buttons under a film file: the file must stay
    text = strong(text)
    fields = {'chat_id': str(chat_id), 'message_id': str(message.id), 'reply_markup': _keyboard(rows)}
    try:
        if photo:
            result = await _with_picture('editMessageMedia', fields, photo, media={'caption': text, 'parse_mode': 'HTML'})
            return result['photo'][-1]['file_id'] if isinstance(result, dict) and result.get('photo') else None
        elif has_picture:
            await _call('editMessageCaption', {**fields, 'caption': text, 'parse_mode': 'HTML'})
        else:
            await _call('editMessageText', {**fields, 'text': text, 'parse_mode': 'HTML', 'link_preview_options': {'is_disabled': True}})
        return
    except Refused as e:
        if 'not modified' in str(e):
            return
        logger.warning(f'Coloured buttons were not changed ({e}). Using plain ones.')
    try:
        if photo:
            await client.edit_message_media(chat_id, message.id, InputMediaPhoto(await _for_pyrogram(photo), caption=text, parse_mode=ParseMode.HTML), reply_markup=plain(rows))
        elif has_picture:
            await client.edit_message_caption(chat_id, message.id, text, parse_mode=ParseMode.HTML, reply_markup=plain(rows))
        else:
            await client.edit_message_text(chat_id, message.id, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=plain(rows))
    except MessageNotModified:
        pass


async def edit_buttons(client, message, rows):
    try:
        await _call('editMessageReplyMarkup', {'chat_id': str(message.chat.id), 'message_id': str(message.id), 'reply_markup': _keyboard(rows)})
    except Refused as e:
        if 'not modified' in str(e):
            return
        try:
            await client.edit_message_reply_markup(message.chat.id, message.id, reply_markup=plain(rows))
        except MessageNotModified:
            pass


async def fetch(url, most=6_000_000):
    """A picture from the internet, or None."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.get(url) as response:
                body = await response.content.read(most) if response.status == 200 else b''
                return body or None
    except Exception:
        return None


def _version():
    """It changes when the pictures or the way they are drawn change, so that old ones are not shown."""
    number = 0
    for path in (Path(__file__).with_name('draw.py'), *sorted(PICTURES.iterdir())):
        number = zlib.crc32(path.read_bytes(), number)
    return number


def _save(name, file_id):
    store = _state['store']
    if store:
        collection, version = store
        soon(collection.replace_one({'_id': name}, {'_id': name, 'file_id': file_id, 'version': version}, upsert=True) if file_id
             else collection.delete_one({'_id': name}))


async def begin(collection):
    """Remember uploaded pictures after a restart, and keep the connection to Telegram open."""
    version = await asyncio.to_thread(_version)
    _state['store'] = collection, version
    try:
        await collection.delete_many({'version': {'$ne': version}})
        async for row in collection.find():
            _sent[row['_id']] = row['file_id']
        logger.info(f'{len(_sent)} pictures are uploaded already')
    except Exception as e:
        logger.warning(f'The uploaded pictures could not be read: {type(e).__name__}')

    async def keep_open():
        while True:
            try:
                await _call('getMe', {})
            except Refused:
                pass
            await asyncio.sleep(KEEP_OPEN)
    soon(keep_open())


_later = set()


def soon(step):
    """Do something without waiting for it."""
    async def run():
        try:
            await step
        except Exception as e:
            logger.info(f'A small step did not work: {type(e).__name__}')
    task = asyncio.create_task(run())
    _later.add(task)
    task.add_done_callback(_later.discard)
    return task


def later(seconds, *steps):
    """Run steps after a while without holding one of the bot's workers. A step is a function that gives a coroutine."""
    async def run():
        await asyncio.sleep(seconds)
        for step in steps:
            try:
                await step()
            except Exception as e:
                logger.info(f'A message could not be deleted: {type(e).__name__}')
    task = asyncio.create_task(run())
    _later.add(task)
    task.add_done_callback(_later.discard)
    return task
