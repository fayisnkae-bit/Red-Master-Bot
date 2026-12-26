"""Connects the app to the running bot."""
import asyncio
import io
import logging
from types import SimpleNamespace
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait, InputUserDeactivated, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from database.ia_filterdb import Media, Media2, db, get_file_details
from info import ADMINS, APP_ADMIN, APP_MODE, APP_URL, BOT_TOKEN, CHNL_LNK, CUSTOM_FILE_CAPTION, GRP_LNK, IS_VERIFY, LOG_CHANNEL, PROTECT_CONTENT, TMDB_API_KEY
from utils import get_size, is_subscribed, temp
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
        file = found[0]
        caption = file.caption or file.file_name
        if CUSTOM_FILE_CAPTION:
            try:
                caption = CUSTOM_FILE_CAPTION.format(file_name=file.file_name, file_size=get_size(file.file_size), file_caption=file.caption or '')
            except Exception:
                logger.exception('CUSTOM_FILE_CAPTION has a mistake')
        try:
            await bot.send_cached_media(
                chat_id=user['id'], file_id=file_id, caption=caption, protect_content=PROTECT_CONTENT,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('📺 𝗠𝗼𝘃𝗶𝗲 𝗚𝗿𝗼𝘂𝗽 🎭', url=GRP_LNK)],
                    [InlineKeyboardButton('🎬 𝗡𝗲𝘄 𝗢𝘁𝘁 𝗠𝗼𝘃𝗶𝗲𝘀 🍿', url=CHNL_LNK)]]))
            return True
        except Exception as e:
            # Most often the person has not started the bot, or blocked it.
            logger.warning(f'App could not send a file directly: {type(e).__name__}')
            return False
    return send


def alert_sender(bot):
    buttons = InlineKeyboardMarkup([[InlineKeyboardButton('🎬 Open app', web_app=WebAppInfo(url=APP_URL))]]) if APP_URL else None

    async def send(user_id, text, picture):
        for photo in (picture, picture, None) if picture else (None, None):
            try:
                if photo:
                    if isinstance(photo, bytes):
                        photo = io.BytesIO(photo)
                        photo.name = 'poster.jpg'
                    await bot.send_photo(chat_id=user_id, photo=photo, caption=text, parse_mode=ParseMode.HTML, reply_markup=buttons)
                else:
                    await bot.send_message(chat_id=user_id, text=text, parse_mode=ParseMode.HTML, reply_markup=buttons)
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
    add_app(web_app, films, bot_token=BOT_TOKEN, bot_name=lambda: temp.U_NAME, admins=ADMINS, everyone=APP_MODE == 'everyone',
            banned=lambda: temp.BANNED_USERS, send=sender(bot), report=reporter(bot, db.app_settings, ADMINS, APP_ADMIN, LOG_CHANNEL), contact=f'https://t.me/{APP_ADMIN}')
    bot.app_task = asyncio.create_task(films.run())
    bot.alert_task = asyncio.create_task(Alerts(films, alert_sender(bot), lambda user: user not in temp.BANNED_USERS).run())
    logger.info(f'Film app is on for {APP_MODE}')
