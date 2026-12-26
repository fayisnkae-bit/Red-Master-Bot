"""Connects the app to the running bot."""
import asyncio
import html
import logging
from types import SimpleNamespace
from pyrogram.enums import ParseMode
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from database.ia_filterdb import Media, Media2, db, get_file_details
from info import ADMINS, APP_ADMIN, APP_MODE, BOT_TOKEN, CHNL_LNK, CUSTOM_FILE_CAPTION, GRP_LNK, IS_VERIFY, LOG_CHANNEL, PROTECT_CONTENT, TMDB_API_KEY
from utils import get_size, is_subscribed, temp
from .films import Films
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


def reporter(bot):
    async def report(user, kind, text):
        name = html.escape(str(user.get('first_name') or 'Member')[:64])
        who = f"<a href=\"tg://user?id={user['id']}\">{name}</a>" + (f" (@{html.escape(str(user['username']))})" if user.get('username') else '')
        message = f"<b>Report from the app</b>\n<b>{kind}</b>\n\n{html.escape(text)}\n\nFrom: {who}\nID: <code>{user['id']}</code>"
        # APP_ADMIN handles reports. The bot can't write to someone who never started it, so then
        # the other admins get the report, and the log channel if none of them can.
        for place, chats in (('APP_ADMIN', [APP_ADMIN]), ('the other admins', ADMINS), ('the log channel', [LOG_CHANNEL])):
            got = False
            for chat in chats:
                try:
                    await bot.send_message(chat, message, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                    got = True
                except Exception as e:
                    logger.warning(f'A report could not be sent to {place}: {type(e).__name__}')
            if got:
                logger.info(f'A report was sent to {place}')
                return True
        return False
    return report


async def start_app(bot, web_app):
    films = Films(db, [Media.collection, Media2.collection], TMDB(TMDB_API_KEY) if TMDB_API_KEY else None)
    await films.load()
    add_app(web_app, films, bot_token=BOT_TOKEN, bot_name=lambda: temp.U_NAME, admins=ADMINS, everyone=APP_MODE == 'everyone',
            banned=lambda: temp.BANNED_USERS, send=sender(bot), report=reporter(bot), contact=f'https://t.me/{APP_ADMIN}')
    bot.app_task = asyncio.create_task(films.run())
    logger.info(f'Film app is on for {APP_MODE}')
