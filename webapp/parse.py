"""Read the film name, year, language and quality from a file name."""
import re
from difflib import SequenceMatcher

LANGS = {
    'ml': ('malayalam', 'mal'), 'hi': ('hindi', 'hin'), 'kn': ('kannada', 'kan'),
    'te': ('telugu', 'tel'), 'en': ('english', 'eng'), 'ta': ('tamil', 'tam'),
    'bn': ('bengali', 'bangla'), 'mr': ('marathi',), 'pa': ('punjabi',),
    'ko': ('korean', 'kor'), 'ja': ('japanese', 'jpn'), 'zh': ('chinese', 'mandarin', 'cantonese'),
    'id': ('indonesian', 'indonesia'), 'th': ('thai',), 'vi': ('vietnamese',), 'ms': ('malay',), 'ur': ('urdu',), 'gu': ('gujarati',),
    'es': ('spanish',), 'fr': ('french',), 'de': ('german',), 'it': ('italian',), 'ru': ('russian',),
    'tr': ('turkish',), 'ar': ('arabic',), 'fa': ('persian',),
}
# What people see, in this order
LANG_NAMES = {'en': 'English', 'ta': 'Tamil', 'ml': 'Malayalam', 'hi': 'Hindi', 'te': 'Telugu', 'kn': 'Kannada', 'bn': 'Bengali',
              'mr': 'Marathi', 'pa': 'Punjabi', 'ko': 'Korean', 'ja': 'Japanese', 'zh': 'Chinese', 'id': 'Indonesian', 'th': 'Thai',
              'vi': 'Vietnamese', 'ms': 'Malay', 'ur': 'Urdu', 'gu': 'Gujarati', 'es': 'Spanish', 'fr': 'French', 'de': 'German',
              'it': 'Italian', 'ru': 'Russian', 'tr': 'Turkish', 'ar': 'Arabic', 'fa': 'Persian'}
WORD_TO_LANG = {word: code for code, words in LANGS.items() for word in words}
QUALITY = re.compile(r'\b(2160|1440|1080|720|576|540|480|360|240)\s?p\b', re.I)
FOUR_K = re.compile(r'\b(4k|uhd)\b', re.I)
YEAR = re.compile(r'\b(19\d\d|20[0-4]\d)\b')
SERIES = re.compile(r'\b(s\d{1,2}\s?(e|ep)\s?\d{1,4}|s\d{1,2}|season\s?\d+|episode\s?\d+|ep\s?\d+)\b', re.I)
EPISODE = re.compile(r'\b(?:s|season)\s*(?P<s>\d{1,2})(?:\s*(?:e|ep|episode)\s*(?P<e>\d{1,4}))?\b|\b(?:ep|episode)\s*(?P<only>\d{1,4})\b', re.I)
# "S01 EP(01-06)" and "S01E01-E06". "S01E01 10bit" is one episode.
UNTIL = re.compile(r'\s*(?:(?:e|ep)\s*(\d{1,4})|(\d{2,4}))\b(?!\s*(?:bit|fps|p\b))', re.I)
VIDEO_EXT = re.compile(r'\b(mkv|mp4|avi|mov|webm|m4v|ts)$', re.I)
# "Malayalam 720p English Subtitles" is a Malayalam film. In "Hindi ESubs" the film is in Hindi.
SUBTITLES = re.compile(r'\b(?:' + '|'.join(WORD_TO_LANG) + r')\s+sub(?:s|title|titles|bed)?\b', re.I)
BRACKETS = re.compile(r'\[([^\]]*)\]|\{([^}]*)\}')
# The film's name ends where the first of these starts.
STOP = re.compile(
    r'\b(web ?dl|web ?rip|web|hdrip|hdtv|blu ?ray|brrip|bdrip|dvd ?rip|dvd|dvdscr|hdcam|cam ?rip|hdts|predvd|pre dvd|'
    r'x ?26[45]|h ?26[45]|hevc|avc|10 ?bit|aac|ddp?|dts|atmos|esubs?|msubs?|subs?|untouched|proper|repack|remastered|'
    r'true|uncut|org|original|multi|dual|dubbed|dubb|dub|audio|hq|hdr|sdr|nf|amzn|dsnp|hs|zee5|mkv|mp4|avi|mov|webm|m4v)\b', re.I)
JUNK = re.compile(r'\[[^\]]*\]|\{[^}]*\}|https?\s*:\S*|\bt me\b\s*\S*|@\w+|\bwww\b\s+\S+\s+(com|org|net|in|me|to|cc|lol|pm)\b', re.I)
CAMERA = re.compile(r'^(vid|img|video|whatsapp|screen ?record\w*|document|file|movie)\b(\s*(wa)?\d+)*$', re.I)


def norm(title):
    """Films with the same norm() are the same film: case, spaces and marks don't matter."""
    text = title.lower().replace('&', ' and ')
    return re.sub(r'[\W_]+', '', text)


def series_key(title):
    """All seasons of a series go together. The year is left out, because each season's files can have their own."""
    return '#series:' + norm(title)


def episode(text):
    """(season, episode, last episode) of "S01E02". The episode is None for a whole season."""
    found = EPISODE.search(text)
    if not found:
        return 1, None, None
    first = found['e'] or found['only']
    last = None
    if first:
        until = UNTIL.match(text, found.end())
        # Without an "E" before it, the second number counts only after "EP": "S01 EP01 06".
        if until and (until[1] or re.search(r'ep(isode)?\s*\d+$', found.group(), re.I)):
            last = int(until[1] or until[2])
        first = int(first)
        last = last if last and first < last < first + 200 else None
    return int(found['s'] or 1), first, last


def film_key(title, year):
    return f"{norm(title)}:{year or ''}"


def alike(a, b):
    a, b = norm(a), norm(b)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0


def is_video(name, mime, kind):
    return kind == 'video' or (mime or '').startswith('video/') or bool(VIDEO_EXT.search((name or '').strip()))


def languages(text):
    text = SUBTITLES.sub(lambda m: ' ' * len(m.group()), text).lower()
    return [(m.start(), WORD_TO_LANG[m.group()]) for m in re.finditer(r'[a-z]+', text) if m.group() in WORD_TO_LANG]


def parse(name, caption=''):
    # The bot saves "@Some_channel" as "@Some channel". The caption often still has the full tag.
    # A caption such as "@Some_channel_Leo_2023_720p" doesn't show where the channel's name ends, so the film's name isn't sure.
    unsure = False
    for tag in re.findall(r'@\w+', caption or ''):
        words = ' '.join(tag[1:].replace('_', ' ').split())
        if len(tag) > 33 or any(p.search(words) for p in (YEAR, QUALITY, SERIES)):
            unsure = unsure or words.lower() in re.sub(r'[_\s]+', ' ', name or '').lower()
            continue
        name = re.sub(re.escape(tag.replace('_', ' ')) + r'(?!\w)', ' ', name or '', flags=re.I)
    text = re.sub(r'\s+', ' ', re.sub(r'[_.+-]', ' ', re.sub(r'@\w+', ' ', name or ''))).strip()
    # "Leo 2023 [Tamil + Hindi]". Brackets at the start hold a channel's name, such as "[Tamil Films]".
    boxed = [code for m in BRACKETS.finditer(text) if m.start() for _, code in languages(m.group(1) or m.group(2) or '')]
    whole = re.sub(r'\s+', ' ', re.sub(r'[\[\](){}]', ' ', text))  # "[S01 E01] Dark"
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

    # Short forms such as "mal" or "tel" count only after the name. "The English Teacher" is a name.
    langs = [code for start, code in languages(flat) if start >= head]
    # A language at the end is not part of the name: "Highland Road Malayalam 720p", "Leo Tamil & Hindi 2023".
    # Right before the year, English stays: "Johnny English 2003".
    words, before = flat[:head].split(), []
    at_year = year and head == year.start()
    while len(words) > 1:
        word = words[-1].lower().strip('&|,/')
        code = WORD_TO_LANG.get(word)
        if (word and not code) or (not word and not before) or (code == 'en' and at_year and not before):
            break
        if code and ' '.join(words[:-1]).lower() in ('the', 'a', 'an'):  # "The Italian 2005" is a name
            break
        words.pop()
        if code:
            before.insert(0, code)
    title = ' '.join(words)
    langs = list(dict.fromkeys(before + langs + boxed))
    title = re.sub(r'\s+', ' ', title).strip(' -–|,:[]{}')
    series = bool(SERIES.search(whole))
    good = bool(re.search(r'[^\W\d_]', title) or (title and year)) and not CAMERA.match(title)
    # A language or "mkv" alone is what is left when the name is missing.
    good = good and not unsure and not VIDEO_EXT.fullmatch(title) and not (not year and title.lower() in WORD_TO_LANG)
    season, first, last = episode(whole) if series else (None, None, None)
    return {'title': title, 'year': int(year.group()) if year else None, 'quality': q, 'langs': langs,
            'series': series, 'named': good, 'clear': good and not series,
            'season': season, 'episode': first, 'last': last}
