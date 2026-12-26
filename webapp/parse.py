"""Read the film name, year, language and quality from a file name."""
import re
from difflib import SequenceMatcher

LANGS = {
    'ml': ('malayalam', 'mal'), 'hi': ('hindi', 'hin'), 'kn': ('kannada', 'kan'),
    'te': ('telugu', 'tel'), 'en': ('english', 'eng'), 'ta': ('tamil', 'tam'),
}
WORD_TO_LANG = {word: code for code, words in LANGS.items() for word in words}
QUALITY = re.compile(r'\b(2160|1440|1080|720|576|540|480|360|240)\s?p\b', re.I)
FOUR_K = re.compile(r'\b(4k|uhd)\b', re.I)
YEAR = re.compile(r'\b(19\d\d|20[0-4]\d)\b')
SERIES = re.compile(r'\b(s\d{1,2}\s?(e|ep)\s?\d{1,3}|s\d{1,2}|season\s?\d+|episode\s?\d+|ep\s?\d+)\b', re.I)
VIDEO_EXT = re.compile(r'\b(mkv|mp4|avi|mov|webm|m4v|ts)$', re.I)
# The film's name ends where the first of these starts.
STOP = re.compile(
    r'\b(web ?dl|web ?rip|web|hdrip|hdtv|blu ?ray|brrip|bdrip|dvd ?rip|dvd|dvdscr|hdcam|cam ?rip|hdts|predvd|pre dvd|'
    r'x ?26[45]|h ?26[45]|hevc|avc|10 ?bit|aac|ddp?|dts|atmos|esubs?|msubs?|subs?|untouched|proper|repack|remastered|'
    r'true|uncut|org|original|multi|dual|audio|hq|hdr|sdr|nf|amzn|dsnp|hs|zee5|mkv|mp4|avi|mov|webm|m4v)\b', re.I)
JUNK = re.compile(r'\[[^\]]*\]|\{[^}]*\}|https?\s*:\S*|\bt me\b\s*\S*|@\w+|\bwww\b\s+\S+\s+(com|org|net|in|me|to|cc|lol|pm)\b', re.I)
CAMERA = re.compile(r'^(vid|img|video|whatsapp|screen ?record\w*|document|file|movie)\b(\s*(wa)?\d+)*$', re.I)


def norm(title):
    """Films with the same norm() are the same film: case, spaces and marks don't matter."""
    text = title.lower().replace('&', ' and ')
    return re.sub(r'[\W_]+', '', text)


def film_key(title, year):
    return f"{norm(title)}:{year or ''}"


def alike(a, b):
    a, b = norm(a), norm(b)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0


def is_video(name, mime, kind):
    return kind == 'video' or (mime or '').startswith('video/') or bool(VIDEO_EXT.search((name or '').strip()))


def parse(name, caption=''):
    # The bot saves "@Some_channel" as "@Some channel". The caption often still has the full tag.
    for tag in re.findall(r'@\w+', caption or ''):
        name = re.sub(re.escape(tag.replace('_', ' ')) + r'(?!\w)', ' ', name or '', flags=re.I)
    text = re.sub(r'\s+', ' ', re.sub(r'[_.+-]', ' ', re.sub(r'@\w+', ' ', name or ''))).strip()
    clean = re.sub(r'\s+', ' ', JUNK.sub(' ', text)).strip()
    text = clean or text
    quality = QUALITY.search(text)
    q = f'{quality.group(1)}p' if quality else ('2160p' if FOUR_K.search(text) else '')

    # The last year is the release year. One at the very start ("2018 2023") is part of the name.
    flat = re.sub(r'[()]', ' ', text)
    years = [m for m in YEAR.finditer(flat) if flat[:m.start()].strip()]
    year = years[-1] if years else None

    ends = [len(flat)]
    if year:
        ends.append(year.start())
    for pattern in (STOP, QUALITY, FOUR_K, SERIES):
        found = next((m for m in pattern.finditer(flat) if flat[:m.start()].strip()), None)
        if found:
            ends.append(found.start())
    head = min(ends)

    langs = []
    for word in re.finditer(r'[a-z]+', flat.lower()):
        code = WORD_TO_LANG.get(word.group())
        # Short forms such as "mal" or "tel" count only after the name. "The English Teacher" is a name.
        if code and (word.start() >= head):
            if code not in langs:
                langs.append(code)
    title = flat[:head]
    if not year:
        # "Highland Road Malayalam 720p": with no year, a language at the end is not part of the name.
        words = title.split()
        while len(words) > 1 and words[-1].lower() in WORD_TO_LANG:
            code = WORD_TO_LANG[words.pop().lower()]
            if code not in langs:
                langs.append(code)
        title = ' '.join(words)
    title = re.sub(r'\s+', ' ', title).strip(' -–|,:')
    series = bool(SERIES.search(flat))
    good = bool(re.search(r'[^\W\d_]', title) or (title and year)) and not CAMERA.match(title)
    return {'title': title, 'year': int(year.group()) if year else None, 'quality': q, 'langs': langs,
            'series': series, 'clear': good and not series}
