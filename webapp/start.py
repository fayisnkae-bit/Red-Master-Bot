"""Connects the app to the running bot."""
import asyncio
import logging
from types import SimpleNamespace
from pyrogram.errors import FloodWait, InputUserDeactivated, UserIsBlocked
from database.ia_filterdb import Media, Media2, db, get_file_details
from info import ADMINS, APP_ADMIN, APP_MODE, APP_URL, BOT_TOKEN, IS_VERIFY, LOG_CHANNEL, PROTECT_CONTENT, TMDB_API_KEY
from look import pages, ui
from look.chat import send_file, wait_sender
from look.store import Waits
from utils import is_subscribed, temp
from .alerts import Alerts
from .films import Films
from .reports import reporter
from .routes import add_app
from .tmdb import TMDB

logger = logging.getLogger(__name__)


def sender(bot):
    async def send(user, file_id):
        person = SimpleNamespace(from_user=SimpleNamespace(id=user['id']))
        # Joining and verifying have their own steps in the chat, so those people go there first.
        if IS_VERIFY or not await is_subscribed(bot, person):
            return False
        found = await get_file_details(file_id)
        if not found:
            return False
        try:
            await send_file(bot, user['id'], found[0], secure=PROTECT_CONTENT)
            return True
        except Exception as e:
            # Most often the person has not started the bot, or blocked it.
            logger.warning(f'App could not send a file directly: {type(e).__name__}')
            return False
    return send


def alert_sender(bot):
    async def send(user_id, text, picture):
        rows = [[ui.b('🎬 Open app', app=APP_URL, style=ui.GREEN)]] if pages.may_use_app(user_id) else []
        rows.append([ui.b('🆕 See the new films', 'new#0#', style=ui.BLUE)])
        if isinstance(picture, str):
            picture = await ui.fetch(picture)
        for photo in (picture, None) if picture else (None, None):
            try:
                await ui.send(bot, user_id, text, rows, (None, photo) if photo else None)
                return True
            except FloodWait as e:
                await asyncio.sleep(e.value)
            except (UserIsBlocked, InputUserDeactivated):
                return False
            except Exception as e:
                logger.warning(f'A new film alert was not sent: {type(e).__name__}')
        return True  # A passing problem: their alerts stay on
    return send


async def start_app(bot, web_app):
    films = Films(db, [Media.collection, Media2.collection], TMDB(TMDB_API_KEY) if TMDB_API_KEY else None)
    await films.load()
    temp.APP = films
    temp.WAITS = Waits(db, films, wait_sender(bot), lambda user: user not in temp.BANNED_USERS)
    temp.REPORT = reporter(bot, db.app_settings, ADMINS, APP_ADMIN, LOG_CHANNEL)
    add_app(web_app, films, bot_token=BOT_TOKEN, bot_name=lambda: temp.U_NAME, admins=ADMINS, everyone=APP_MODE == 'everyone',
            banned=lambda: temp.BANNED_USERS, send=sender(bot), report=temp.REPORT, contact=f'https://t.me/{APP_ADMIN}')
    bot.app_task = asyncio.create_task(films.run())
    bot.alert_task = asyncio.create_task(Alerts(films, alert_sender(bot), lambda user: user not in temp.BANNED_USERS).run())
    bot.wait_task = asyncio.create_task(temp.WAITS.run())
    logger.info(f'Film app is on for {APP_MODE}')
