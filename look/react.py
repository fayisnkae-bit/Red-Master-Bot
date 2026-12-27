"""A happy emoji on every message people send, with Telegram's big pop-up animation."""
import logging
import random
import re
import time
from . import ui

logger = logging.getLogger(__name__)
# Telegram lets bots use only its own list of emojis. These suit any message, also a sad one or a complaint.
EMOJIS = ('🔥', '❤', '🎉', '🤩', '😍', '👏', '⚡', '🏆', '😎', '💯', '👍', '🥰', '🆒')
MOST = 5000  # Chats whose last emoji is remembered
_last, _wait = {}, {'until': 0}


def choose(chat_id):
    """Any emoji, but not the same one twice in a row in one chat."""
    emoji = random.choice([e for e in EMOJIS if e != _last.get(chat_id)])
    if len(_last) >= MOST:
        _last.clear()
    _last[chat_id] = emoji
    return emoji


async def react(chat_id, message_id):
    if time.time() < _wait['until']:
        return
    fields = {'chat_id': str(chat_id), 'message_id': message_id, 'is_big': True,
              'reaction': [{'type': 'emoji', 'emoji': choose(chat_id)}]}
    try:
        await ui._call('setMessageReaction', fields, small=True)
    except ui.Refused as e:
        # Too many at once: Telegram says how many seconds to wait. Only the emojis wait, not the answers.
        slow = re.search(r'retry after (\d+)', str(e))
        if slow:
            _wait['until'] = time.time() + int(slow[1]) + 1
        # A group may have turned reactions off, or the message is already deleted. Then there is no emoji.
        logger.info(f'No emoji on a message: {e}')
