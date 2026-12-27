import logging
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.errors import MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from database.ia_filterdb import db
from info import ADMINS, APP_ADMIN, APP_MODE, APP_URL
from webapp.reports import STATUS, buttons, changed, is_admin, runs_channel

logger = logging.getLogger(__name__)

if APP_MODE != 'off' and APP_URL:
    who = filters.user(ADMINS) if APP_MODE == 'admins' else filters.all

    @Client.on_message(filters.command('app') & filters.private & filters.incoming & who)
    async def open_app(bot, message):
        await message.reply(
            'Tap the button to open the app.',
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('📺 Open Movies Website 🍿', web_app=WebAppInfo(url=APP_URL))]]))

    @Client.on_message(filters.command('reports') & filters.channel)
    async def use_channel(bot, message):
        if not await runs_channel(bot, message.chat.id, [*ADMINS, APP_ADMIN]):
            logger.warning('/reports was sent in a channel that no bot admin runs')
            return await message.reply('An admin of this bot must also be an admin of this channel. Then send /reports again.')
        await db.app_settings.update_one({'_id': 'reports'}, {'$set': {'chat': message.chat.id}}, upsert=True)
        logger.info('The report channel was set')
        await message.reply('✅ Reports from the app will come to this channel now.')

    @Client.on_callback_query(filters.regex(r'^report#'))
    async def report_status(bot, query):
        status = query.data.split('#')[1]
        if not is_admin(query.from_user, ADMINS, APP_ADMIN):
            return await query.answer('Only admins of the bot can change this.', show_alert=True)
        if status not in STATUS or not query.message or not query.message.text:
            return await query.answer()
        try:
            await query.message.edit_text(changed(query.message.text.html, status, query.from_user.first_name or 'Admin'),
                                          parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=buttons(status))
        except MessageNotModified:
            pass
        await query.answer(STATUS[status].split(' #')[0])
