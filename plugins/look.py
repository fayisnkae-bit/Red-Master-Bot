"""The buttons and pages of the bot's look. This file loads before pm_filter, so its buttons are answered here."""
import re
import time
from pyrogram import Client, filters
from pyrogram.enums import ChatAction
from pyrogram.types import ForceReply
from info import IS_VERIFY
from look import chat, fans, pages, react, ui, voice
from look.files import Results, film_of, full_name, read, under_file
from look.ui import mention
from utils import is_subscribed, temp
from database.ia_filterdb import get_file_details

REPORT_TEXT = '⚑ Report A Problem'
FIND_TEXT = '🔍 Write the film name'
reported = {}


async def show(client, query, view, said=None):
    photo, text, rows = view
    ui.soon(query.answer(said))
    await ui.edit(client, query.message, text, rows, photo)


async def yours(query, state):
    if state.user in (0, query.from_user.id):
        return True
    await query.answer(chat.NOT_YOURS, show_alert=True)
    return False


async def listed(query):
    """Whether the film list is on."""
    if temp.APP is None:
        await query.answer('This is not ready yet. Please try again in a minute.', show_alert=True)
    return temp.APP is not None


# Pages

@Client.on_callback_query(filters.regex(r'^(' + '|'.join(['start', 'help', *pages.PAGES, *pages.ADMIN_PAGES]) + r')$'))
async def open_page(client, query):
    view = pages.page(query.data, query.from_user)
    if not view:
        return await query.answer('Only admins of the bot can open this.', show_alert=True)
    if not chat.private(query.message.chat):  # Pages from older messages in groups
        return await chat.open_bot(query, 'help' if query.data != 'start' else 'hi')
    await show(client, query, view)


@Client.on_callback_query(filters.regex(r'^how$'))
async def how(client, query):
    await query.answer(pages.HOW, show_alert=True)


@Client.on_callback_query(filters.regex(r'^find$'))
async def find(client, query):
    ui.soon(query.answer())
    await ask_name(client, query.message.chat.id)


async def ask_name(client, chat_id, reply_to=None):
    await client.send_message(chat_id, f'<b>{FIND_TEXT}</b>\nFor example: Sintel 2010', parse_mode=ui.ParseMode.HTML, reply_to_message_id=reply_to,
                              reply_markup=ForceReply(selective=bool(reply_to), placeholder='Film name and year'))


# The list behind /

def gets_emoji(_, __, message):
    """Every message in the bot's own chat. In groups what people write, but not commands and not messages of other bots."""
    user = message.from_user
    if message.service or user and (user.is_bot or user.id in temp.BANNED_USERS) or message.chat.id in temp.BANNED_CHATS:
        return False
    return chat.private(message.chat) or bool(message.text) and not message.text.startswith('/')


# Its own handler group, so the message still gets its normal answer. Nothing waits for the emoji.
@Client.on_message((filters.private | filters.group) & filters.incoming & filters.create(gets_emoji), group=-1)
async def emoji(client, message):
    ui.soon(react.react(message.chat.id, message.id))


@Client.on_message(filters.command('search') & filters.incoming)
async def search(client, message):
    name = message.text.partition(' ')[2].strip()
    if not name:
        return await ask_name(client, message.chat.id, None if chat.private(message.chat) else message.id)
    from plugins.pm_filter import give_filter  # It loads after this file
    message.text = type(message.text)(name)
    await give_filter(client, message)  # The same as writing the name, with the group's own settings


if voice.ON:
    @Client.on_message(filters.private & filters.voice & filters.incoming)
    async def by_voice(client, message):
        if message.from_user:
            ui.soon(client.send_chat_action(message.chat.id, ChatAction.TYPING))
            await voice.answer(client, message)

    @Client.on_message(filters.private & filters.video_note & filters.incoming)
    async def by_video(client, message):
        await voice.not_a_voice(client, message)


@Client.on_message((filters.command('website') | filters.private & filters.regex(f'^{re.escape(pages.BELOW)}$')) & filters.incoming)
async def website(client, message):
    if message.from_user:
        private = chat.private(message.chat)
        await ui.send(client, message.chat.id, *pages.website(message.from_user, private), reply_to=None if private else message.id)


@Client.on_callback_query(filters.regex(r'^rp$'))
async def ask_report(client, query):
    ui.soon(query.answer())
    await client.send_message(query.message.chat.id, f'<b>{REPORT_TEXT}</b>\nWrite the problem in one message. If it is about a film, write its name too.',
                              reply_markup=ForceReply(placeholder='What is the problem?'), parse_mode=ui.ParseMode.HTML)


def answers_report(_, __, message):
    asked = message.reply_to_message
    return bool(asked and asked.from_user and asked.from_user.is_self and (asked.text or '').startswith(REPORT_TEXT) and not message.text.startswith('/'))


@Client.on_message(filters.private & filters.text & filters.incoming & filters.create(answers_report))
async def take_report(client, message):
    user, now = message.from_user, time.time()
    recent = [t for t in reported.get(user.id, []) if now - t < 3600]
    if len(recent) >= 5:
        return await message.reply('You sent many reports already. Please try again in an hour.')
    reported[user.id] = recent + [now]
    sent = await chat.report(client)({'id': user.id, 'first_name': user.first_name, 'username': user.username}, 'From the bot chat', message.text[:1000])
    await message.reply('✅ Thank you. Your report was sent to the admin.' if sent else 'The report could not be sent. Please contact the admin.')


# Films in the private chat

@Client.on_callback_query(filters.regex(r'^(new|mine|add)#'))
async def open_list(client, query):
    kind, page, lang = query.data.split('#')
    if await listed(query):
        await show(client, query, await chat.film_list(kind, query.from_user, int(page), lang))


@Client.on_message(filters.command('mylist') & filters.private & filters.incoming)
async def my_list(client, message):
    if temp.APP is not None:
        photo, text, rows = await chat.film_list('mine', message.from_user)
        await ui.send(client, message.chat.id, text, rows, photo)


@Client.on_message(filters.command('mycard') & filters.private & filters.incoming)
async def my_card(client, message):
    await fans.show(client, message.from_user)


@Client.on_callback_query(filters.regex(r'^card$'))
async def open_card(client, query):
    ui.soon(query.answer())
    await fans.show(client, query.from_user, message=query.message)


@Client.on_callback_query(filters.regex(r'^opencard#'))
async def open_closed_card(client, query):
    ui.soon(query.answer())
    await fans.open_closed(client, query.from_user, query.message, new=query.data.endswith('new'))


@Client.on_callback_query(filters.regex(r'^nl#'))
async def list_languages(client, query):
    if await listed(query):
        ui.soon(query.answer())
        await ui.edit_buttons(client, query.message, chat.new_languages(query.data.split('#')[1]))


@Client.on_callback_query(filters.regex(r'^film#'))
async def open_film(client, query):
    _, film_id, *where = query.data.split('#')
    if not await listed(query):
        return
    film = temp.APP.visible(film_id)
    if not film or not chat.film_files(film):
        return await query.answer('This film is not here any more.', show_alert=True)
    ui.soon(query.answer())
    await chat.film_view(client, query.message, query.from_user, film, '#'.join(where))


@Client.on_callback_query(filters.regex(r'^rm#'))
async def remove_saved(client, query):
    if await listed(query):
        await temp.APP.save(query.from_user.id, query.data.split('#')[1], False)
        await show(client, query, await chat.film_list('mine', query.from_user))


@Client.on_callback_query(filters.regex(r'^sv#'))
async def save_from_list(client, query):
    if not await listed(query):
        return
    _, film_id, page = query.data.split('#')
    films, user = temp.APP, query.from_user
    if not films.visible(film_id):
        return await query.answer('This film is not here any more.', show_alert=True)
    on = film_id not in await films.saved(user.id)
    await films.save(user.id, film_id, on)
    await show(client, query, await chat.film_list('add', user, int(page)), 'Saved' if on else 'Removed')


@Client.on_callback_query(filters.regex(r'^al(#|$)'))
async def alerts(client, query):
    if not await listed(query):
        return
    choice = query.data.partition('#')[2]
    if choice in chat.CHOICES:
        await chat.change_alert(query.from_user, choice)
    inside = choice in ('more', 'other', *chat.OTHERS)
    await show(client, query, await (chat.other_alerts if inside else chat.alerts_page)(query.from_user))


@Client.on_callback_query(filters.regex(r'^wx#'))
async def stop_waiting(client, query):
    if await listed(query):
        await temp.WAITS.remove(query.from_user.id, query.data.split('#')[1])
        await show(client, query, await chat.alerts_page(query.from_user))


# Under a film file

@Client.on_callback_query(filters.regex(r'^of#'))
async def other_files(client, query):
    file_id, films = query.data[3:], temp.APP
    film = film_of(films, file_id) if films is not None else None
    if film and film['getfile']:
        ui.soon(query.answer())
        return await chat.film_view(client, query.message, query.from_user, film)
    found = await get_file_details(file_id)
    file = read(file_id, found[0].file_name, found[0].file_size, found[0].caption) if found else None
    files = (await chat.search(chat.SOURCES, file.title, False))[0] if file and file.clear else []
    if len(files) < 2:
        return await query.answer('There are no other files of this film.', show_alert=True)
    ui.soon(query.answer())
    results = await chat.make_results(query.message.chat, f'{query.message.chat.id}-{query.message.id}o', query.from_user.id, files, search=file.title)
    await ui.send(client, query.message.chat.id, results.text(mention(query.from_user)), await chat.result_rows(query.message.chat, results))


@Client.on_callback_query(filters.regex(r'^my#'))
async def save_film(client, query):
    if not await listed(query):
        return
    file_id, films = query.data[3:], temp.APP
    film = film_of(films, file_id)
    if not film:
        return await query.answer('This film is not in the film list, so it can’t be saved.', show_alert=True)
    on = film['_id'] not in await films.saved(query.from_user.id)
    await films.save(query.from_user.id, film['_id'], on)
    await query.answer('Saved in 📁 My saved movies.' if on else 'Removed from your saved movies.')
    await ui.edit_buttons(client, query.message, under_file(file_id, films, on))


# Search results

@Client.on_callback_query(filters.regex(r'^(pg|ql|lg|sl|sq|bk)#'))
async def change_results(client, query):
    what, key, *value = query.data.split('#')
    results = await chat.find_state(client, query, key, Results)
    if not results or not await yours(query, results):
        return
    if what == 'pg':
        page = int(value[0])
        if not 0 <= page < results.pages():
            return await query.answer('This is the first page.' if page < 0 else 'This is the last page.')
        results.page = page
    elif what in ('sl', 'sq'):
        setattr(results, 'lang' if what == 'sl' else 'q', value[0])
        results.page = 0
    ui.soon(query.answer())
    if what in ('ql', 'lg'):
        return await chat.show_choices(client, query, results, 'language' if what == 'lg' else 'quality')
    await chat.show_results(client, query, results, back=what != 'pg')


@Client.on_callback_query(filters.regex(r'^all#'))
async def send_everything(client, query):
    key, user = query.data.split('#')[1], query.from_user
    results = await chat.find_state(client, query, key, Results)
    if not results or not await yours(query, results):
        return
    count = len(results.on_page())
    if chat.private(query.message.chat):
        await query.answer(f'Sending {count} files.')
    # Joining the channel, verifying and starting the bot all happen in the private chat.
    elif IS_VERIFY or not await is_subscribed(client, query) or not await chat.knows_bot(user.id):
        return await chat.open_bot(query, f'all_{key}')
    else:
        await query.answer(f'I am sending {count} files to your chat with me.', show_alert=True)
    from plugins import commands
    await commands.start(client, commands.private_message(client, user, f'all_{key}'))


# Films that were not found

@Client.on_callback_query(filters.regex(r'^sg#'))
async def suggestion(client, query):
    _, key, film_id = query.data.split('#')
    asked = await chat.find_state(client, query, key, chat.Asked)
    if not asked or not await yours(query, asked):
        return
    film = temp.APP.visible(film_id) if temp.APP is not None and film_id else None
    message = query.message.reply_to_message or query.message
    place = query.message.chat
    if film and chat.film_files(film):
        ui.soon(query.answer())
        message.from_user = query.from_user
        if getattr(asked, 'said', False):
            await voice.give(client, message, film)
        else:
            await chat.send_results(client, message, chat.film_files(film), film=film, search=asked.title)
    elif film_id:
        return await query.answer('This film is not here any more.', show_alert=True)
    else:
        ui.soon(query.answer())
        if getattr(asked, 'said', False):
            await voice.not_heard(client, message)
        else:
            await chat.not_here(client, place, query.from_user, asked, message.id)
    await client.delete_messages(place.id, query.message.id)


@Client.on_callback_query(filters.regex(r'^wait#'))
async def tell_me(client, query):
    key, user = query.data.split('#')[1], query.from_user
    asked = await chat.find_state(client, query, key, chat.Asked)
    if not asked or not await listed(query):
        return
    if not await chat.knows_bot(user.id):  # The bot can only write to people who started it
        return await chat.open_bot(query, f'wait_{key}')
    if await temp.WAITS.has(user.id, asked.title, asked.year):
        return await query.answer('I will message you when it is added. You can stop this in My Alerts.', show_alert=True)
    if not await temp.WAITS.add(user.id, asked.title, asked.year):
        return await query.answer('You are waiting for 20 films already. Remove one in My Alerts first.', show_alert=True)
    await query.answer(f'OK! I will message you when {full_name(asked.title, asked.year)[:100]} is added.', show_alert=True)
    # Everyone sees the same message, so it changes only for the person who asked.
    who = query.message.reply_to_message.from_user if query.message.reply_to_message else None
    mine = user.id == asked.user
    text, rows = await chat.missing_view(asked, mention(who or user), mine or await temp.WAITS.has(asked.user, asked.title, asked.year))
    if not (query.message.photo and chat.draw.can_write(asked.title)):
        text = chat.name_first(asked, text)
    await ui.edit(client, query.message, text, rows, await chat.missing_photo(asked, True) if mine and query.message.photo else None)


@Client.on_callback_query(filters.regex(r'^shut#'))
async def shut(client, query):
    asked = await chat.find_state(client, query, query.data.split('#')[1], chat.Asked)
    if asked and await yours(query, asked):
        ui.soon(query.answer())
        await client.delete_messages(query.message.chat.id, query.message.id)


# Buttons from before this look

@Client.on_callback_query(filters.regex(r'^(next_|lang#|select_lang|spol#|send_fall)'))
async def old_buttons(client, query):
    await query.answer(chat.OLD, show_alert=True)
