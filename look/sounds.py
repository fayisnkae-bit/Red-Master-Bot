"""Finds the film that sounds like what someone said. Speech recognition writes Malayalam, Hindi and Tamil with many
mistakes and in different letters, so the sounds are compared, not the spelling."""
import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

# Words around the name, in the way they are written after `spell`
AROUND = set('''film films filim movie movies muvi muvie mubi mumi cinema sinima sinema cinima sinimaa padam patam padham parama picture send give get want need find show search
please pliz plis me my i the a an to for of can could you is that this file files download watch bro sir hello hi hey
venam venom venum vename vendum ventum veendum vendam vennam ayakkumo ayakku ayakkuka ayakkoo tharumo tharo taro tarumo tharu undo undoo anuppu anupu anuppunga kodu
chahiye cahiye chahie cahie chahe cahe mujhe muje mujh bhejo bejo bhej bhejiye do dedo dijiye dijie de ek vali vala wali wala ka ki ke hai mein main enikku enikk oru onnu enakku
malayalam tamil hindi telugu english kannada dubbed full hd new'''.split())
NUMBERS = {'one': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5', 'randu': '2', 'rand': '2', 'irandu': '2', 'rendu': '2', 'moonnu': '3', 'munnu': '3',
           'moondru': '3', 'mundru': '3', 'tin': '3', 'teen': '3', 'naalu': '4', 'part': '', 'chapter': '', 'ii': '2', 'iii': '3'}
SURE, MAYBE, AHEAD = 0.84, 0.6, 0.12

# Letters of Hindi and Tamil by the names Unicode gives them; Malayalam, Telugu, Kannada and Bengali have the same names
SIGN = {'AA': 'a', 'CANDRA A': 'a', 'CANDRA E': 'e', 'CANDRA O': 'o', 'VOCALIC R': 'ri', 'EE': 'e', 'OO': 'o', 'II': 'i', 'UU': 'u', 'SHORT E': 'e', 'SHORT O': 'o'}
LETTER = {'NGA': 'ng', 'NYA': 'ny', 'NNA': 'n', 'NNNA': 'n', 'TTA': 't', 'TTHA': 't', 'DDA': 'd', 'DDDHA': 'd', 'DDHA': 'd', 'RRA': 'r', 'LLA': 'l', 'LLLA': 'zh', 'SSA': 'sh', 'CA': 'ch'}


def spell(text):
    """The text in small English letters."""
    out = []
    for x in unicodedata.normalize('NFC', text or ''):
        name = unicodedata.name(x, '')
        if x.isdecimal():
            out.append(str(unicodedata.digit(x)))
            continue
        got = re.match(r'(DEVANAGARI|TAMIL|MALAYALAM|TELUGU|KANNADA|BENGALI) (LETTER|VOWEL SIGN|SIGN) (?:CHILLU )?(.+)', name)
        if not got:
            out += [c for c in unicodedata.normalize('NFKD', x).lower() if c.isascii()] if x.isascii() or 'LATIN' in name else ' '
            continue
        script, kind, what = got.groups()
        if kind == 'SIGN':
            if what == 'VIRAMA' and out[-1:] == ['a']:
                out.pop()
            elif what in ('ANUSVARA', 'CANDRABINDU'):
                out.append('m' if script == 'MALAYALAM' else 'n')
            elif what == 'NUKTA' and len(out) > 1 and out[-2] in ('ph', 'j'):
                out[-2] = {'ph': 'f', 'j': 'z'}[out[-2]]
        elif kind == 'VOWEL SIGN':
            if out[-1:] == ['a']:
                out.pop()
            out.append(SIGN.get(what, what.lower()))
        elif what[0] in 'AEIOU' or what in SIGN:
            out.append(SIGN.get(what, what.lower()))
        elif len(what) > 1 and what.endswith('A'):
            out += [LETTER.get(what, what[:-1].lower()), 'a']
        else:
            out.append(what.lower())  # A letter without a vowel
    return re.sub(r'[^a-z0-9]+', ' ', ''.join(out).replace("'", '')).strip()


def sound(word):
    """The same letters for sounds that are often mixed up."""
    for a, b in (('ph', 'f'), ('gh', 'g'), ('kh', 'k'), ('ck', 'k'), ('tch', 'c'), ('ch', 'c'), ('sh', 's'), ('zh', 'l'), ('th', 't'), ('dh', 'd'), ('bh', 'b'), ('jh', 'j'),
                 ('x', 'ks'), ('q', 'k'), ('w', 'v'), ('z', 's'), ('ee', 'i'), ('ea', 'i'), ('oo', 'u'), ('ou', 'u'), ('y', 'i'), ('ce', 'se'), ('ci', 'si')):
        word = word.replace(a, b)
    word = word.replace('c', 'k' if 'c' in word and not re.search('c[aiueo]|c$', word) else 'c')
    word = re.sub('[e]', 'i', re.sub('[o]', 'u', word))
    word = re.sub(r'(?<=[a-z])a$', '', word) if len(word) > 3 else word
    return re.sub(r'([a-z])\1+', r'\1', word)


def _pairs(text):
    whole = ''.join(map(sound, _words(text)))
    return {whole[i:i + 2] for i in range(len(whole) - 1)}


@lru_cache(4000)
def _title_pairs(title):
    return _pairs(title)


def nearest(texts, titles, most=40):
    """The places of the titles worth comparing closely. Comparing them all would be slow with many films."""
    if len(titles) <= most:
        return range(len(titles))
    heard = [_pairs(t) for t in texts]

    def shared(place):
        pairs = _title_pairs(titles[place][0])
        return max(len(pairs & h) for h in heard) / (len(pairs) or 1)
    return sorted(range(len(titles)), key=shared, reverse=True)[:most]


def _words(text):
    return [NUMBERS.get(w, w) for w in spell(text).split() if NUMBERS.get(w, w)]


def _alike(a, b):
    if not a or not b:
        return 0
    bones = [re.sub('[aiu]', '', x) or x for x in (a, b)]
    return .5 * SequenceMatcher(None, a, b, False).ratio() + .5 * SequenceMatcher(None, *bones, False).ratio()


def score(heard, title):
    """0 to 1: how much of what was heard sounds like this title, and nothing else."""
    said, name = _words(heard), _words(title)
    core = [w for w in said if w not in AROUND] or said
    goal, best = ''.join(map(sound, name)), 0
    whole = sum(len(sound(w)) for w in core)
    for words in ([said, core] if core != said else [said]):
        for i in range(len(words)):
            for j in range(i + 1, min(len(words), i + len(name) + 3) + 1):
                part = words[i:j]
                near = _alike(''.join(map(sound, part)), goal)
                if near <= best:
                    continue
                used = sum(len(sound(w)) for w in part if w in core)
                best = max(best, near * (.55 + .45 * min(1, used / whole)))
    numbers = [{w for w in x if w.isdecimal() and len(w) < 3} for x in (said, name)]
    return best * (.8 if numbers[0] != numbers[1] else 1)


def find(heard, titles):
    """(sure, places): the places in `titles` that sound like one of the `heard` texts, the best one first. `sure` is for the first one."""
    year = {y for h in heard for y in re.findall(r'\b(?:19|20)\d\d\b', spell(h))}
    texts = [re.sub(r'\b(?:19|20)\d\d\b', ' ', spell(h)) for h in heard]
    texts = [t for t in texts if t.strip()]
    if not texts:
        return False, []
    rank = []
    for place in nearest(texts, titles):
        title, when = titles[place]
        each = sorted((score(t, title) for t in texts), reverse=True)
        points = .8 * each[0] + .2 * sum(each) / len(each)
        if year and when:
            points += .06 if str(when) in year else -.2
        rank.append((points, place))
    rank.sort(key=lambda x: (-x[0], x[1]))
    good = [x for x in rank if x[0] >= MAYBE][:4]
    others = [p for p, i in rank[1:] if titles[i][0].lower() != titles[rank[0][1]][0].lower()]
    return bool(good) and good[0][0] >= SURE and good[0][0] - (others[0] if others else 0) >= AHEAD, [i for _, i in good]
