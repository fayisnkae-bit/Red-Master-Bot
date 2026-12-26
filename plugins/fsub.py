"""The step before a file: joining the owner's channel."""
import asyncio
import html
from datetime import datetime
from logging import getLogger
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import FloodWait, UserNotParticipant
from database.ia_filterdb import get_file_details
from database.join_reqs import JoinReqs
from info import ADMINS, AUTH_CHANNEL, REQ_CHANNEL
from look import ui
from look.chat import JOINS
from look.files import LANGUAGES, full_name, read

logger = getLogger(__name__)
INVITE_LINK = None
db = JoinReqs
WAIT_FOR_JOIN = 300
MEMBERS = (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER, ChatMemberStatus.RESTRICTED)


def set_global_invite(url: str):
    global INVITE_LINK
    INVITE_LINK = url


async def invite_link(client):
    """One link for everyone: making a new one each time is slow."""
    if INVITE_LINK is None:
        try:
            link = await client.create_chat_invite_link(chat_id=REQ_CHANNEL or int(AUTH_CHANNEL), creates_join_request=bool(REQ_CHANNEL))
        except FloodWait as e:
            await asyncio.sleep(e.value)
            return await invite_link(client)
        set_global_invite(link.invite_link)
    return INVITE_LINK


async def joined_channel(client, user):
    """Whether this person joined the channel, or asked to join it."""
    if REQ_CHANNEL and await db().get_user(user.id):
        return True
    try:
        member = await client.get_chat_member(REQ_CHANNEL or int(AUTH_CHANNEL), user.id)
    except UserNotParticipant:
        return False
    if member.status not in MEMBERS:
        return False
    if REQ_CHANNEL:  # A member from before: remembered, so that the other checks know it too
        await db().add_user(user.id, user.first_name, user.username, datetime.now())
    return True


async def film_line(file_id):
    found = await get_file_details(file_id) if file_id else None
    if not found:
        return '<b>🎬 Almost there!</b>\n'
    file = read(file_id, found[0].file_name, found[0].file_size, found[0].caption)
    name = full_name(file.title, file.year) if file.clear else found[0].file_name
    about = ' · '.join(x for x in (html.escape(name[:150]), file.episode, file.q, ', '.join(LANGUAGES[x] for x in file.langs[:3])) if x)
    return f'<b>🎬 {about}</b>\nYour file is ready!\n'


async def ForceSub(client, user, payload, file_id=None):
    """True when this person can have files. If not, they get the join message, and `payload` is opened when they join."""
    if user.id in ADMINS or not (AUTH_CHANNEL or REQ_CHANNEL):
        return True
    try:
        if await joined_channel(client, user):
            return True
        link = await invite_link(client)
    except Exception:
        logger.exception('The join step does not work. Is the bot an admin of the channel?')
        await client.send_message(user.id, 'Something went wrong. Please try again in a minute.')
        return False
    ask = '<b>Request to join</b>' if REQ_CHANNEL else '<b>Join</b>'
    text = (await film_line(file_id) + f'\nTap the button below, then tap {ask}. I will send the file here directly.\n'
            '<blockquote>താഴെയുള്ള ബട്ടൺ അമർത്തി ചാനലിൽ ചേരൂ. ഫയൽ ഉടൻ ഇവിടെ വരും.</blockquote>')
    sent = await ui.send(client, user.id, text, [[ui.b('📢 Join the channel, I will send the file', url=link, style=ui.BLUE)]], 'join')
    before = await JOINS.keep(user.id, payload, sent.id)
    if before:
        await forget(client, user.id, before['message'])
    if not REQ_CHANNEL:  # Without join requests, Telegram does not tell the bot, so it looks for a while
        asyncio.create_task(watch(client, user, sent.id))
    return False


async def forget(client, user_id, message_id):
    try:
        await client.delete_messages(user_id, message_id)
    except Exception as e:
        logger.info(f'A join message could not be deleted: {type(e).__name__}')


async def watch(client, user, message_id):
    for _ in range(WAIT_FOR_JOIN // 3):
        await asyncio.sleep(3)
        waiting = await JOINS.rows.find_one({'_id': user.id})
        if not waiting or waiting['message'] != message_id:
            return
        if await joined_channel(client, user):
            return await after_joining(client, user)


async def after_joining(client, user):
    """Remove the join message and open what the person asked for."""
    waiting = await JOINS.take(user.id)
    if not waiting:
        return
    from plugins import commands
    await forget(client, user.id, waiting['message'])
    await commands.start(client, commands.private_message(client, user, waiting['payload']), joined=ui.name_of(user))
