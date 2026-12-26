from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from info import ADMINS, APP_MODE, APP_URL

if APP_MODE != 'off' and APP_URL:
    who = filters.user(ADMINS) if APP_MODE == 'admins' else filters.all

    @Client.on_message(filters.command('app') & filters.private & filters.incoming & who)
    async def open_app(bot, message):
        await message.reply(
            'Tap the button to open the app.',
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🎬 Open app', web_app=WebAppInfo(url=APP_URL))]]))
