"""The bot's pages in a private chat: welcome, help, and the pages for group owners and admins."""
from info import ADMINS, APP_ADMIN, APP_MODE, APP_URL, CHNL_LNK, GRP_LNK
from utils import temp
from .ui import RED, b, bold, name_of, send_keys

ADMIN = f'https://t.me/{APP_ADMIN}'


OPEN = '📺 Open Movies Website 🍿'
BELOW = '📺 Open Movie Website 🍿'  # Under the typing box


def may_use_app(user_id):
    return bool(APP_URL) and temp.APP is not None and (APP_MODE == 'everyone' or APP_MODE == 'admins' and user_id in ADMINS)


def bot_link(payload=''):
    return f'https://t.me/{temp.U_NAME}' + (f'?start={payload}' if payload else '')


def home(user):
    listed = temp.APP is not None
    return 'welcome', (f"{bold('🎟 YOUR MOVIE TICKET')}\n\n{bold('👤 Guest:')} {name_of(user)}\n{bold('💺 Seat:')} The best one\n"
                       f"{bold('🕘 Show time:')} Any time you like\n{bold('🍿 Popcorn:')} Bring your own 😄\n\n"
                       f"<blockquote>{bold('✍️ Write a movie name to start')}\nFor example: Sintel 2010</blockquote>"), [
        [b(OPEN, app=APP_URL, style=RED)] if may_use_app(user.id) else [],
        [b('🔍 Search', 'find')] + ([b('🆕 New films', 'new#0#')] if listed else []),
        [b('🔔 My alerts', 'al'), b('📁 My saved movies', 'mine#0#')] if listed else [],
        [b('📺 Movie group', url=GRP_LNK), b('🍿 New OTT films', url=CHNL_LNK)],
        [b('❔ Help', 'help', style=RED), b('➕ Add to group', url=f'https://t.me/{temp.U_NAME}?startgroup=true', style=RED)]]


async def button_below(user):
    """The website's button under the typing box. Telegram adds it only together with a message, and takes it away when that
    message is deleted, so each person gets one small message, once. The button writes its words, and the answer opens the app:
    Telegram does not tell the app who someone is when it is opened from there directly."""
    if not may_use_app(user.id):
        return
    people = temp.APP.users
    if not (await people.find_one({'_id': user.id}) or {}).get('button') and await send_keys(user.id, '🍿', BELOW):
        await people.update_one({'_id': user.id}, {'$set': {'button': True}}, upsert=True)


def website(user, private):
    """The answer to /website. Telegram does not allow buttons that open an app in groups, so there it goes through the bot's chat."""
    if not may_use_app(user.id):
        return bold('📺 Movies Website') + '\n\nIt is not open for everyone yet. Write a film name here to get a film.', []
    return bold('📺 Movies Website') + '\n\nTap the button to open it.', [[b(OPEN, app=APP_URL, style=RED) if private else b(OPEN, url=bot_link('website'), style=RED)]]


def in_group(user):
    """The answer to /start in a group, and the text under a new member's ticket."""
    return (f'<b>Hello {name_of(user)} 👋</b>\nGood to have you here.\n\nTo get a film, write its name in this group.\n'
            '<blockquote>Sintel 2010</blockquote>'), [
        [b('🤖 Start the bot', url=bot_link('hi'))],
        [b('❔ How to search', 'how'), b('🍿 New OTT films', url=CHNL_LNK)]]


HOW = 'Write the film name in this group, like Sintel 2010.\nThen tap a file. The bot sends it to you.'


def back(to='help'):
    return [b('‹ Back', to)]


def commands(title, *rows, note=''):
    return f'<b>{title}</b>\n{note}\n' + '\n'.join(f'{name} – {what}' for name, what in rows)


# Name: (picture, text, buttons)
PAGES = {
    'owners': ('owners', '<b>👥 For group owners</b>\nLet your members get films in your own group.\n\n'
               '<b>1.</b> Add the bot to your group.\n<b>2.</b> Make it an admin there.\n<b>3.</b> Write a film name to try it.\n\n'
               'To change how the bot works in your group, send /settings there.', lambda: [
                   [b('➕ Add to group', url=f'https://t.me/{temp.U_NAME}?startgroup=true')],
                   [b('💬 Auto replies', 'filters'), b('🔗 Connect a group', 'coct')],
                   [b('🔎 Film search', 'autofilter'), b('📦 File links', 'store_file')],
                   [b('🧰 More commands', 'extra')], back()]),
    'filters': ('owners', '<b>💬 Auto replies</b>\nThe bot can answer a word with your own message. For example, someone writes “rules” and the bot sends the rules.',
                lambda: [[b('In my group', 'manuelfilter'), b('In all groups', 'global_filters')], back('owners')]),
    'manuelfilter': ('owners', commands('💬 Auto replies in my group', ('/filter', 'add an auto reply'), ('/filters', 'see all of them'), ('/del', 'delete one'),
                                        ('/delall', 'delete all (only the group owner)'),
                                        note='The bot must be an admin of the group. Only group admins can use these.\n'),
                     lambda: [[b('🔘 Add buttons', 'button')], back('filters')]),
    'button': ('owners', '<b>🔘 Buttons in auto replies</b>\nWrite the button after your message.\n\n<b>A link:</b>\n'
               '<code>[Our channel](buttonurl:https://t.me/telegram)</code>\n\n<b>A small message:</b>\n'
               '<code>[Tap me](buttonalert:Hello!)</code>\n\nA small message can have up to 64 letters.', lambda: [back('manuelfilter')]),
    'global_filters': ('owners', commands('💬 Auto replies in all groups', ('/gfilter', 'add one'), ('/gfilters', 'see all of them'), ('/delg', 'delete one'),
                                          ('/delallg', 'delete all'), note='Only admins of this bot can use these.\n'), lambda: [back('filters')]),
    'autofilter': ('owners', '<b>🔎 Film search in your group</b>\n<b>1.</b> Make the bot an admin of your group.\n<b>2.</b> Send /connect in the group.\n'
                   '<b>3.</b> Send /settings and turn on Auto-Filter.\n\n<b>Your own files:</b> make the bot an admin of your channel and forward its last message here. '
                   'An admin of this bot checks it first.', lambda: [back('owners')]),
    'coct': ('owners', commands('🔗 Connect a group', ('/connect', 'connect a group to this chat'), ('/disconnect', 'stop it'), ('/connections', 'see your groups'),
                                note='Then you can manage the group from this chat. Only group admins can do this.\n'), lambda: [back('owners')]),
    'store_file': ('owners', commands('📦 File links', ('/link', 'a link for one file'), ('/batch', 'one link for many files'), ('/plink', 'like /link, but nobody can forward the file'),
                                      ('/pbatch', 'like /batch, but nobody can forward the files'), note='Make a link that sends a file to everyone who opens it.\n'),
                   lambda: [back('owners')]),
    'extra': ('owners', commands('🧰 More commands', ('/id', 'the ID of a person or group'), ('/info', 'about a person'), ('/imdb', 'about a film'),
                                 ('/mylist', 'the movies you saved')), lambda: [back('owners')]),
    'about': ('about', f'<b>MASTER 4.0</b>\nFilms in your language.\n\nOwner: @{APP_ADMIN}\n\n'
              'Pictures: “Sintel” and “Tears of Steel”, © Blender Foundation, '
              '<a href="https://creativecommons.org/licenses/by/3.0/">CC BY 3.0</a>, cropped and recoloured.',
              lambda: [[b('💬 Contact admin', url=ADMIN)], [b('📺 Movie group', url=GRP_LNK), b('Source code', 'source')], back()]),
    'source': ('about', '<b>💻 Projects and source code</b>\nFor any project or source code, please ask the admin.',
               lambda: [[b('💬 Contact admin', url=ADMIN)], back('about')]),
    'owner_info': ('about', f'<b>Bot owner</b>\n@{APP_ADMIN}', lambda: [[b('💬 Contact admin', url=ADMIN)], back('start')]),
}
ADMIN_PAGES = {
    'admin': ('admin', '<b>🛠 Admin tools</b>\nOnly admins see this.', lambda: [
        [b('📊 Status', 'stats'), b('📣 Broadcast', 'ad_send')], [b('🗂 Files', 'ad_files'), b('👤 Users', 'ad_users')], back()]),
    'ad_send': ('admin', commands('📣 Broadcast', ('/broadcast', 'to all people who use the bot'), ('/grp_broadcast', 'to all groups'), ('/send', 'to one person'),
                                  note='Write your message, then reply to it with:\n'), lambda: [back('admin')]),
    'ad_files': ('admin', commands('🗂 Files', ('/delete', 'reply to a file with this to remove it'), ('/deletefiles', 'remove cam copies'), ('/channel', 'the channels the bot takes files from'),
                                   ('/setskip', 'where to start when taking files from a channel'), ('/logs', 'the last errors')), lambda: [back('admin')]),
    'ad_users': ('admin', commands('👤 Users', ('/users', 'all people'), ('/chats', 'all groups'), ('/ban', 'stop a person'), ('/unban', 'let them in again'),
                                   ('/leave', 'leave a group'), ('/disable', 'stop the bot in a group'), ('/enable', 'start it there again'),
                                   ('/totalrequests', 'how many people asked to join the channel')), lambda: [back('admin')]),
}


def page(name, user):
    """(picture, text, buttons), or None when there is no such page for this person."""
    if name == 'start':
        return home(user)
    if name == 'help':
        return 'help', bold('✍️ WRITE\nWrite the movie name here or in the group.\n\n🎧 CHOOSE\nPick your language and quality.\n\n'
                            '🍿 WATCH\nI send you the file. Enjoy the show!\n\n'
                            '<blockquote>💡 Tip: add the year to find it faster.</blockquote>'), [
            [b('💬 Contact admin', url=ADMIN)], [b('⚑ Report a problem', 'rp')],
            [b('👥 Group owners', 'owners'), b('ℹ️ About', 'about')],
            [b('🛠 Admin tools', 'admin')] if user.id in ADMINS else [], [b('🏠 Home', 'start')]]
    found = PAGES.get(name) or (ADMIN_PAGES.get(name) if user.id in ADMINS else None)
    if not found:
        return None
    title, line, rest = found[1].partition('\n')
    return found[0], bold(title) + line * 2 + rest.lstrip('\n'), found[2]()
