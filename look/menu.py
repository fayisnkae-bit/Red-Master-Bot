"""What people see around the chat: the list behind the Menu button, the description, the about text and the bot's picture."""
import logging
import zlib
from pathlib import Path
from info import ADMINS, APP_ADMIN, APP_MODE
from .pages import may_use_app
from .ui import Refused, _call, bold

logger = logging.getLogger(__name__)
PICTURE = Path(__file__).parent.parent / 'about' / 'bot.jpg'


# (command, what the menu says)
WEBSITE = ('website', bold('📺 Open Movies Website 🍿'))
START = ('start', bold("🧐 Check If I'm Alive"))
SEARCH = ('search', bold('🔍 Search Movies And Series'))
STATUS = ('status', bold('📊 Total Files And Users'))
MY_LIST = ('mylist', bold('📁 My Saved Movies'))
FAN_CARD = ('mycard', bold('🕵️ Take Your Mysterious Card 🎁'))

# People see this before they press Start. At most 512 letters, and a bold letter counts as two.
DESCRIPTION = bold('''📺 Your cinema files are here 🍿

🔍 SEARCH
Write a movie name

🎧 CHOOSE
Pick your language and quality

🎬 WATCH
Get your file in seconds

🔔 ALERTS
Know when a new movie is added

👇 Tap START and enjoy the show!''')
# On the bot's profile, and in links to the bot. At most 120 letters. The name of the admin stays plain, so that it is a link.
ABOUT = bold(f'🎬 Your cinema files are here\n💬 Admin: @{APP_ADMIN}')


async def _try(method, fields, photo=None, part='photo'):
    try:
        await _call(method, fields, photo, part)
        return True
    except Refused as e:
        logger.warning(f'{method} did not work: {e}')
        return False


def _list(*commands):
    return [{'command': name, 'description': words} for name, words in commands]


async def set_up(settings):
    """`settings` is the collection that remembers what was set, so that later changes in BotFather are kept."""
    menu = {'type': 'commands'}  # The Menu button, which opens the list
    everyone = may_use_app(0)
    await _try('setMyCommands', {'commands': _list(START, *([WEBSITE] if everyone else []), MY_LIST, FAN_CARD, SEARCH, STATUS), 'scope': {'type': 'all_private_chats'}})
    await _try('setMyCommands', {'commands': _list(START, *([WEBSITE] if everyone else []), SEARCH), 'scope': {'type': 'all_group_chats'}})
    await _try('setChatMenuButton', {'menu_button': menu})
    for admin in (x for x in ADMINS if isinstance(x, int)):
        allowed = may_use_app(admin)
        # This does not work for an admin who never started the bot. The others still get theirs.
        await _try('setMyCommands', {'commands': _list(START, *([WEBSITE] if allowed else []), MY_LIST, FAN_CARD, SEARCH, STATUS), 'scope': {'type': 'chat', 'chat_id': admin}})
        await _try('setChatMenuButton', {'chat_id': str(admin), 'menu_button': menu})

    picture = PICTURE.read_bytes()
    done = await settings.find_one({'_id': 'profile'}) or {}
    for name, mark, step in (
            ('description', DESCRIPTION, ('setMyDescription', {'description': DESCRIPTION})),
            ('about', ABOUT, ('setMyShortDescription', {'short_description': ABOUT})),
            ('picture', zlib.crc32(picture), ('setMyProfilePhoto', {'photo': {'type': 'static', 'photo': 'attach://file'}}, picture, 'file'))):
        if done.get(name) != mark and await _try(*step):
            await settings.update_one({'_id': 'profile'}, {'$set': {name: mark}}, upsert=True)
    logger.info(f'The menu is set. The website is open for {APP_MODE}')
