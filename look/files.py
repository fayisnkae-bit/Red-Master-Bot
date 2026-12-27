"""File names, captions, and the list of files a search finds."""
import html
import re
import time
from collections import Counter, OrderedDict
from types import SimpleNamespace
from pyrogram.enums import ParseMode
from info import CHNL_LNK, CUSTOM_FILE_CAPTION, GRP_LNK
from webapp.parse import SERIES, norm, parse
from .ui import b, bold

LANGUAGES = {'en': 'English', 'ta': 'Tamil', 'ml': 'Malayalam', 'hi': 'Hindi', 'te': 'Telugu', 'kn': 'Kannada', 'bn': 'Bengali',
             'mr': 'Marathi', 'pa': 'Punjabi', 'ko': 'Korean', 'ja': 'Japanese', 'zh': 'Chinese'}
# Words people add to a film's name. They are left out when nothing is found with them.
EXTRA = re.compile(r'\b(pl[sz]+|plea?se?|send|give|gib|me|need|want|i|the file|file|files|full|movies?|films?|cinema|hd|download|link|bro|bruh|sir|'
                   r'admin|hello|hi|undo|kittumo|tharu(mo)?|venam|ayakku(mo)?)\b', re.I)
MOST, KEEP, HOUR = 300, 200, 3600


def size_text(size):
    size = float(size or 0)
    for unit in ('Bytes', 'KB', 'MB'):
        if size < 1000:
            return f'{size:.0f} {unit}'
        size /= 1024
    return f'{size:.1f} GB'.replace('.0 GB', ' GB')


def quality_number(q):
    return int(q[:-1]) if q else 0


class File(SimpleNamespace):
    """One file: id, name, size, caption, and what its name says (title, year, episode, q, langs)."""


def read(file_id, name, size, caption='', **known):
    got = parse(name or '', caption or '')
    part = SERIES.search(re.sub(r'[_.+-]', ' ', name or ''))
    return File(**{**dict(file_id=file_id, file_name=name or '', file_size=size or 0, caption=caption, title=got['title'], year=got['year'],
                          episode=re.sub(r'\s+', ' ', part.group()).upper() if part else '', q=got['quality'], langs=got['langs'],
                          clear=bool(got['title'] and (got['clear'] or got['series']))), **known})


def about(file):
    """1080p · English, Tamil · 1.2 GB"""
    return ' · '.join(x for x in (file.episode, file.q, ', '.join(LANGUAGES[x] for x in file.langs[:3]), size_text(file.file_size)) if x)


def full_name(title, year):
    return f'{title} ({year})' if year else title


def label(file, with_name):
    if not file.clear or not (file.q or file.langs or file.episode):
        return f'{size_text(file.file_size)} · {file.file_name}'[:120]
    name = ''
    if with_name:
        short = file.title if len(file.title) <= 30 else file.title[:29].rstrip() + '…'
        name = f"{short}{f' {file.year}' if file.year else ''} · "
    return name + about(file)


def you_said(said):
    """The first line of an answer to a voice message."""
    return f"{bold('🎤 You said:')} {html.escape(said)}\n\n" if said else ''


def caption(name, size, original=None, video=True, joined=None, said=''):
    """The text under a sent file. CUSTOM_FILE_CAPTION, if the owner set one, is used instead."""
    if CUSTOM_FILE_CAPTION:
        try:
            return {'caption': CUSTOM_FILE_CAPTION.format(file_name=name or '', file_size=size_text(size), file_caption=original or '')}
        except Exception:
            pass
    file = read('', name, size, original)
    if file.clear:
        text = f'<b>{html.escape(file.title)}</b>' + (f' ({file.year})' if file.year else '')
    else:
        text = f"<b>{html.escape(name or 'Your file')}</b>"
    text += f'\n{about(file)}'
    if video:
        text += '\n\nEnjoy the film! 🍿'
    if joined:
        text = f"<b>✅ Thank you for joining, {joined}!</b>\nHere is your {'film' if video else 'file'}.\n\n" + text
    text = you_said(said) + text
    return {'caption': text[:1000], 'parse_mode': ParseMode.HTML}


def links():
    return [b('📺 Movie group', url=GRP_LNK), b('🍿 New OTT films', url=CHNL_LNK)]


def under_file(file_id, films=None, saved=False):
    """The buttons under a sent file."""
    first = [b('🎞 Other files', f'of#{file_id}')]
    if films and film_of(films, file_id):
        first.append(b('✓ Saved', f'my#{file_id}') if saved else b('➕ Save movie', f'my#{file_id}'))
    return [first, links()]


def film_of(films, file_id):
    """The app's film that this file belongs to, if people can see it."""
    return next((f for f in films.films.values() if any(x['id'] == file_id for x in f['files']) and films.is_shown(f)), None)


# Searching

def pattern(words):
    words = [re.escape(w) for w in words.split()]
    if not words:
        return None
    if len(words) == 1:
        return re.compile(r'(\b|[\.\+\-_])' + words[0] + r'(\b|[\.\+\-_])', re.I)
    return re.compile(r'.*[\s\.\+\-_()]'.join(words), re.I)


def clean(text):
    return re.sub(r'\s+', ' ', re.sub(r'[()\[\]{}:,;!?"“”|*`~_.+-]+', ' ', text or '')).strip()


async def search(sources, text, in_captions=True):
    """(files, total). The newest files come first."""
    wanted = clean(text)
    for words in dict.fromkeys((wanted, clean(EXTRA.sub(' ', wanted)))):
        regex = pattern(words)
        if not regex:
            continue
        where = {'$or': [{'file_name': regex}, {'caption': regex}]} if in_captions else {'file_name': regex}
        rows, total = [], 0
        for source in reversed(sources):
            total += await source.count_documents(where)
            if len(rows) < MOST:
                rows += await source.find(where, sort=[('$natural', -1)]).limit(MOST - len(rows)).to_list(None)
        if rows:
            return [read(r['_id'], r.get('file_name'), r.get('file_size'), r.get('caption')) for r in rows], total
    return [], 0


def in_order(files, text=''):
    """Films with exactly this name first. Files of one film stay together, the best quality first."""
    title, seen = parse(text)['title'] or text, {}
    wanted = {norm(title), norm(EXTRA.sub(' ', title))}
    for f in files:
        seen.setdefault((norm(f.title), f.year), len(seen))
    return sorted(files, key=lambda f: (norm(f.title) not in wanted, seen[(norm(f.title), f.year)], f.episode, -quality_number(f.q), ','.join(f.langs), -f.file_size))


class Results:
    """What one person searched for, and the page, language and quality they chose."""
    def __init__(self, key, user, files, total=None, film=None, search='', back='', secure=False, per_page=10, group=True, deleted=False, cap='', said=''):
        self.key, self.user, self.search = key, user, search
        self.files = files if film else in_order(files, search)
        self.total, self.film, self.back = max(total or 0, len(files)), film, back
        self.secure, self.per_page, self.group, self.deleted, self.cap = secure, per_page, group, deleted, cap
        self.said = said  # What was heard, when they asked by voice
        self.lang = self.q = ''
        self.page, self.name, self.at = 0, '', time.time()

    def films(self):
        return {(norm(f.title), f.year) for f in self.files}

    def chosen(self, lang=None, q=None):
        lang, q = self.lang if lang is None else lang, self.q if q is None else q
        return [f for f in self.files if (not lang or lang in f.langs) and (not q or f.q == q)]

    def pages(self):
        return max(1, -(-len(self.chosen()) // self.per_page))

    def on_page(self):
        self.page = min(max(self.page, 0), self.pages() - 1)
        return self.chosen()[self.page * self.per_page:(self.page + 1) * self.per_page]

    def languages(self):
        count = Counter(x for f in self.chosen(lang='') for x in f.langs)
        return [(x, count[x]) for x in LANGUAGES if count[x]]

    def qualities(self):
        count = Counter(f.q for f in self.chosen(q='') if f.q)
        return sorted(count.items(), key=lambda x: -quality_number(x[0]))

    def text(self, who):
        if self.cap:  # The group's own IMDb text
            return self.cap
        count = len(self.chosen())
        if not self.lang and not self.q:
            count = self.total
        found = f"{count} {'file' if count == 1 else 'files'} found"
        picked = ' · '.join(x for x in (self.q, LANGUAGES.get(self.lang)) if x)
        lines = [f'🎬 <b>{html.escape(self.name)}</b>'] if self.name else []
        lines.append((f'{found}' if self.said else f'For {who} · {found}') + (f' · {picked}' if picked else '') + ('. Choose one. 👇' if self.said else ''))
        if self.total > len(self.files):
            lines.append(f'The newest {len(self.files)} are shown. Write the full name and year to find yours faster.')
        if self.deleted:
            lines.append('⏳ Deleted after 10 minutes')
        return you_said(self.said) + '\n'.join(lines)

    def choose_text(self, who, what):
        only = 'this film has' if len(self.films()) == 1 else 'these files have'
        return f"For {who} · <b>Choose the {what}</b>\n" + (f'Only {"languages" if what == "language" else "qualities"} {only} are shown.')

    def rows(self, button, single=True):
        """`button(file)` gives what a tapped file does: {'data': …} or {'url': …}."""
        rows, choose = [], []
        if self.q or len(self.qualities()) > 1:
            choose.append(b(f'🎞 {self.q or "Quality"}', f'ql#{self.key}'))
        if self.lang or len(self.languages()) > 1:
            choose.append(b(f'🌐 {LANGUAGES.get(self.lang, "Language")}', f'lg#{self.key}'))
        rows.append(choose)
        named = len(self.films()) > 1
        for f in self.on_page():
            text = label(f, named)
            if single:
                rows.append([b(text, **button(f))])
            else:
                size = size_text(f.file_size)
                rows.append([b(text.replace(f' · {size}', '').replace(f'{size} · ', ''), **button(f)), b(size, **button(f))])
        if len(self.on_page()) > 1:
            rows.append([b('📥 Send all to me', f'all#{self.key}')])
        if self.pages() > 1:
            rows.append([b('‹', f'pg#{self.key}#{self.page - 1}'), b(f'{self.page + 1} / {self.pages()}', 'pages'), b('›', f'pg#{self.key}#{self.page + 1}')])
        if self.back:
            rows.append([b('‹ Back', self.back)])
        return rows

    def language_rows(self):
        return self._choices('sl', [(x, f'{LANGUAGES[x]} · {n}') for x, n in self.languages()], self.lang, 'All languages')

    def quality_rows(self):
        return self._choices('sq', [(x, f'{x} · {n}') for x, n in self.qualities()], self.q, 'All')

    def _choices(self, kind, choices, now, everything):
        rows = [[b(('' if now else '✓ ') + everything, f'{kind}#{self.key}#')]]
        buttons = [b(('✓ ' if x == now else '') + text, f'{kind}#{self.key}#{x}') for x, text in choices]
        rows += [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
        return rows + [[b('‹ Back to the files', f'bk#{self.key}')]]


class Recent(OrderedDict):
    """The newest searches. Older ones are forgotten, so memory stays small."""
    def keep(self, key, value):
        self[key] = value
        self.move_to_end(key)
        while len(self) > KEEP or len(self) > 1 and time.time() - next(iter(self.values())).at > HOUR:
            self.popitem(last=False)
        return value


RECENT = Recent()
