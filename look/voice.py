"""Film names said in a voice message. A small Cloudflare Worker (voice/worker.js) writes down what was said."""
import asyncio
import html
import logging
import time
import aiohttp
from info import LOG_CHANNEL, NO_RESULTS_MSG, USE_CAPTION_FILTER, VOICE_KEY, VOICE_URL
from Script import script
from utils import get_settings, temp
from . import chat, sounds, ui
from .files import clean, search
from .ui import b, bold, mention

logger = logging.getLogger(__name__)
ON = bool(VOICE_URL and VOICE_KEY)
LONGEST, BIGGEST, PER_HOUR = 30, 1_000_000, 30
WRITE = [[b('✍️ Write The Name', 'find')]]
EXAMPLE = 'For example: Tears of Steel 2012'
asked = {}


class NotWorking(Exception):
    """The Worker did not answer, or its free minutes of today are used."""


async def ask(**what):
    """The Worker's answer."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            async with session.post(VOICE_URL, headers={'Authorization': f'Bearer {VOICE_KEY}', **what.pop('headers', {})}, **what) as response:
                if response.status != 200:
                    raise NotWorking(f'{response.status} {(await response.text())[:200]}')
                return await response.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        raise NotWorking(type(e).__name__) from None


async def hear(sound):
    """What the sound is like in each language that was tried. All of them are guesses."""
    return [str(x) for x in (await ask(data=sound, headers={'Content-Type': 'audio/ogg'})).get('heard', [])]


async def name_in(heard):
    """The film name in these texts, in English letters, or ''."""
    return clean(str((await ask(json={'texts': heard})).get('name') or ''))


def too_many(user_id):
    now = time.time()
    recent = [t for t in asked.get(user_id, []) if now - t < 3600]
    if len(recent) < PER_HOUR:
        recent.append(now)
        asked[user_id] = recent
        return False
    return True


async def answer(client, message):
    """Someone sent a voice message. One file is sent straight away. With more files, they choose."""
    user, place, voice = message.from_user, message.chat, message.voice

    async def say(title, text, rows=WRITE):
        await ui.send(client, place.id, f"{bold('🎤 ' + title)}\n\n{text}", rows, reply_to=message.id)

    if voice.duration and voice.duration > LONGEST or (voice.file_size or 0) > BIGGEST:
        return await say('This voice is too long', f'Please say only the movie name and the year.\n{EXAMPLE}')
    if too_many(user.id):
        return await say('Many voice messages', 'Please write the movie name, or try again in an hour.')
    try:
        heard = await hear(bytes((await client.download_media(message, in_memory=True)).getbuffer()))
        films = [f for f in temp.APP.shown() if chat.film_files(f)] if temp.APP is not None else []
        sure, places = sounds.find(heard, [(temp.APP.title(f), f['year'] or f['info'].get('year')) for f in films])
        near = [films[i] for i in places]
        name = '' if near else await name_in(heard) if heard else ''
    except NotWorking as e:
        logger.warning(f'Voice search did not work: {e}')
        return await say('Voice search is resting now', 'Please write the movie name.')

    if sure:
        return await give(client, message, near[0])
    if near:
        state = chat.ask_state(f'{place.id}-{message.id}', user, temp.APP.title(near[0]))
        state.said = True
        rows = [[b(chat.full_name(temp.APP.title(f), f['year'] or f['info'].get('year')), f"sg#{state.key}#{f['_id']}")] for f in near]
        return await say('Did you mean one of these?', 'Tap the right movie.', rows + [[b('❌ None Of These', f'sg#{state.key}#')]])
    if not name:
        return await not_heard(client, message)
    # Files that are not in the film list yet, for example a series
    files, total = await search(chat.SOURCES, name, USE_CAPTION_FILTER)
    if files:
        return await chat.send_results(client, message, files, total=total, search=name, said=name)
    if NO_RESULTS_MSG:
        await client.send_message(chat_id=LOG_CHANNEL, text=script.NORSLTS.format(user.id, mention(user), html.escape(name)))
    await chat.not_found(client, message, name, said=name)


async def not_heard(client, message):
    await ui.send(client, message.chat.id, f"{bold('🎤 I could not hear a movie name')}\n\nPlease say only the name and the year, slowly.\n{EXAMPLE}", WRITE, reply_to=message.id)


async def not_a_voice(client, message):
    """Telegram has one button for voices and round videos, and bots can't hide the video."""
    await ui.send(client, message.chat.id, f"{bold('🎤 Please send a voice, not a video')}\n\nTap the camera button once. It changes to the microphone.\nThen hold it and say the movie name.", WRITE, reply_to=message.id)


async def give(client, message, film):
    """Send a film they asked for by voice: its file, or the list when it has more."""
    files, title, user = chat.film_files(film), temp.APP.title(film), message.from_user
    if len(files) > 1:
        return await chat.send_results(client, message, files, film=film, search=title, said=title)
    from plugins import commands  # It loads after this file
    ident = 'filep' if (await get_settings(message.chat.id)).get('file_secure') else 'file'
    await commands.start(client, commands.private_message(client, user, f'{ident}_{files[0].file_id}'), said=title)
