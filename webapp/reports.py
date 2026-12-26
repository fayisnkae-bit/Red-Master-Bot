"""Reports from the app: sent to a channel, where admins mark each one as being worked on or fixed."""
import html
import logging
from pymongo import ReturnDocument
from pyrogram.enums import ChatMemberStatus, ParseMode
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)
# Tapping the hashtag in the channel lists every report with that status.
STATUS = {'new': '🔴 New #new', 'working': '🟡 Working on it #working', 'fixed': '🟢 Fixed #fixed'}


def buttons(status):
    choices = {'new': (('🟡 Working on it', 'working'), ('🟢 Fixed', 'fixed')),
               'working': (('🟢 Fixed', 'fixed'),), 'fixed': (('↩️ Open again', 'new'),)}[status]
    return InlineKeyboardMarkup([[InlineKeyboardButton(text, callback_data=f'report#{to}') for text, to in choices]])


def message(number, user, kind, text):
    name = html.escape(str(user.get('first_name') or 'Member')[:64])
    who = f"<a href=\"tg://user?id={user['id']}\">{name}</a>" + (f" (@{html.escape(str(user['username']))})" if user.get('username') else '')
    return f"{STATUS['new']}\n<b>Report {number}: {kind}</b>\n\n{html.escape(text)}\n\nFrom: {who}\nID: <code>{user['id']}</code>"


def changed(old_html, status, admin_name):
    """The same report with a new first line."""
    line = STATUS[status] + ('' if status == 'new' else f' · {html.escape(admin_name[:64])}')
    return line + '\n' + old_html.split('\n', 1)[-1]


def is_admin(user, admins, app_admin):
    name = (getattr(user, 'username', None) or '').lower()
    names = {str(a).lstrip('@').lower() for a in (*admins, app_admin) if isinstance(a, str) and a}
    return bool(user) and (user.id in admins or bool(name) and name in names)


async def runs_channel(bot, chat_id, people):
    """Whether one of the bot's admins is an admin of this channel. Anyone can add a bot to a channel of their own."""
    for person in people:
        try:
            member = await bot.get_chat_member(chat_id, person)
        except Exception:
            continue  # Not in the channel
        if member.status in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR):
            return True
    return False


def reporter(bot, settings, admins, app_admin, log_channel):
    async def report(user, kind, text):
        count = await settings.find_one_and_update({'_id': 'reports'}, {'$inc': {'count': 1}}, upsert=True, return_document=ReturnDocument.AFTER)
        body = message(count['count'], user, kind, text)
        # With a report channel, nobody gets reports in their chat with the bot. Without one, a person does. The bot can't
        # write to someone who never started it. The log channel comes last, so that no report is lost.
        places = [('the report channel', [count['chat']])] if count.get('chat') else [('APP_ADMIN', [app_admin]), ('the other admins', admins)]
        for place, chats in (*places, ('the log channel', [log_channel])):
            got = False
            for chat in chats:
                try:
                    await bot.send_message(chat_id=chat, text=body, parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=buttons('new'))
                    got = True
                except Exception as e:
                    logger.warning(f'A report could not be sent to {place}: {type(e).__name__}')
            if got:
                logger.info(f'A report was sent to {place}')
                return True
        return False
    return report
