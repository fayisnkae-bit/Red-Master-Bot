"""Pictures made for one person or one film: the ticket with a seat number, and film banners."""
import asyncio
import io
import logging
from functools import lru_cache
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
from .ui import PICTURES

logger = logging.getLogger(__name__)
FONT = str(PICTURES / 'oswald-bold.ttf')
SEAT = (2085, 622, 460)  # Centre and widest size of the number on ticket.jpg
W, H = 2560, 1244
LINE = {'language': 1072, 'quality': 1072, 'missing': 1076, 'waiting': 1132}  # Where the film's name goes
PALE = '#9ecbff'


@lru_cache(maxsize=64)
def _font(size):
    return ImageFont.truetype(FONT, size)


@lru_cache(maxsize=1)
def _letters():
    from string import ascii_letters, digits
    return set(ascii_letters + digits + " .,:;!?&'’\"()-–—/+·éèêàáâäãåçëíîïñóôöõúûü")


def can_write(text):
    """Whether the font has these letters. Malayalam, for example, would show as empty boxes."""
    return bool(text) and set(text) <= _letters()


def _fit(text, size, width, least=56):
    while size > least and _font(size).getlength(text) > width:
        size -= 8
    return _font(size)


def _jpeg(image):
    out = io.BytesIO()
    image.convert('RGB').save(out, 'JPEG', quality=88)
    return out.getvalue()


def _ticket(seat):
    image = Image.open(PICTURES / 'ticket.jpg').convert('RGB')
    x, y, width = SEAT
    layer = Image.new('RGBA', (640, 440))
    ImageDraw.Draw(layer).text((320, 220), seat, font=_fit(seat, 270, width), fill='#2f8fe6', anchor='mm')
    layer = layer.rotate(3, Image.BICUBIC)
    image.paste(layer, (x - 320, y - 220), layer)
    return _jpeg(image)


def _with_line(name, line):
    """One of our pictures with the film's name on it."""
    image, most = Image.open(PICTURES / f'{name}.jpg').convert('RGB'), 1050
    font = _fit(line, 100, most, 72)
    while font.getlength(line) > most:
        line = line[:-2].rstrip('… ') + '…'
    ImageDraw.Draw(image).text((140, LINE[name]), line, font=font, fill=PALE, anchor='ls')
    return _jpeg(image)


def _lines(text, size, width):
    """The title on one or two lines, as big as it fits."""
    words = text.split()
    while True:
        lines = ['']
        for word in words:
            longer = f'{lines[-1]} {word}'.strip()
            if _font(size).getlength(longer) <= width or not lines[-1]:
                lines[-1] = longer
            else:
                lines.append(word)
        if len(lines) <= 2 and all(_font(size).getlength(x) <= width for x in lines) or size <= 88:
            return lines[:2], _font(size)
        size -= 12


def _card(poster, size, angle=0, light=1.05):
    """A poster with round corners and a thin light edge."""
    w, h = size
    card = ImageEnhance.Brightness(ImageOps.fit(poster, size, Image.LANCZOS, centering=(.5, .3))).enhance(light)
    outside, inside = Image.new('L', (w * 2, h * 2)), Image.new('L', (w * 2, h * 2))
    ImageDraw.Draw(outside).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), 100, fill=255)
    ImageDraw.Draw(inside).rounded_rectangle((8, 8, w * 2 - 9, h * 2 - 9), 92, fill=255)
    outside, inside = outside.resize(size, Image.BOX), inside.resize(size, Image.BOX)
    card = Image.composite(card, Image.new('RGB', size, '#e1f0ff'), inside)
    card.putalpha(outside)
    return card.rotate(angle, Image.BICUBIC, expand=True) if angle else card


def _put(image, card, x, y):
    """Place a card by its centre, with a soft shadow."""
    x, y, pad = x - card.width // 2, y - card.height // 2, 15
    small = card.getchannel('A').resize((card.width // 8, card.height // 8)).point(lambda a: a * .62)
    shadow = Image.new('L', (small.width + 2 * pad, small.height + 2 * pad))
    shadow.paste(small, (pad, pad + 3))
    shadow = shadow.filter(ImageFilter.GaussianBlur(5.5)).resize((shadow.width * 8, shadow.height * 8), Image.BICUBIC)
    image.paste('#02060d', (x - pad * 8, y - pad * 8), shadow)
    image.paste(card, (x, y), card)


@lru_cache(maxsize=1)
def _play():
    button = Image.new('RGBA', (480, 480))
    draw = ImageDraw.Draw(button)
    draw.ellipse((20, 20, 460, 460), fill=(255, 255, 255, 60))
    draw.ellipse((50, 50, 430, 430), fill=(47, 143, 230, 240))
    draw.polygon([(190, 145), (190, 335), (345, 240)], fill='white')
    return button.resize((240, 240), Image.LANCZOS)


def _banner(title, year, body):
    """The film's name and year, and its poster in front of two darker copies. Without a poster, the city scene."""
    poster = None
    if body:
        try:
            poster = ImageOps.exif_transpose(Image.open(io.BytesIO(body))).convert('RGB')
        except Exception:
            logger.info('A poster could not be opened')
    image = Image.open(PICTURES / ('film.jpg' if poster else 'blank.jpg')).convert('RGB')
    if poster:
        side = _card(poster, (540, 784), 0, .52)
        _put(image, side.rotate(13, Image.BICUBIC, expand=True), 1684, 660)
        _put(image, side.rotate(-13, Image.BICUBIC, expand=True), 2224, 660)
        _put(image, _card(poster, (704, 1024)), 1954, 620)
        image.paste(_play(), (1954 - 120, 620 - 120), _play())
    draw = ImageDraw.Draw(image)
    y = 1102
    if can_write(year):
        draw.text((140, y), year, font=_font(100), fill=PALE, anchor='ls')
        y -= 162
    if can_write(title):
        lines, font = _lines(title.upper(), 256, 1200)
        for line in reversed(lines):
            draw.text((132, y), line, font=font, fill='white', anchor='ls')
            y -= int(font.size * 1.12)
    return _jpeg(image)


async def ticket(number):
    return await asyncio.to_thread(_ticket, f'M{number}')


async def with_line(name, line):
    return await asyncio.to_thread(_with_line, name, line)


async def banner(title, year, body=None):
    return await asyncio.to_thread(_banner, title or '', str(year or ''), body)


def _fan(name, seat, level, movies, friends, title):
    """`level`, `movies` and `friends` can be '?' on a closed card."""
    image = Image.open(PICTURES / 'fan.jpg').convert('RGB')
    draw = ImageDraw.Draw(image)
    draw.text((110, 170), 'MASTER 4.0', font=_font(84), fill=PALE, anchor='ls')
    draw.text((110, 270), 'MYSTERIOUS CARD', font=_font(68), fill='white', anchor='ls')
    draw.text((104, 650), name, font=_fit(name, 280, 1640, 96), fill='white', anchor='ls')
    draw.text((110, 800), title, font=_font(110), fill=PALE, anchor='ls')
    for x, number, word in ((110, movies, 'MOVIE'), (500, friends, 'FRIEND')):
        draw.text((x, 1020), str(number), font=_font(130), fill='white', anchor='ls')
        draw.text((x, 1130), word + 'S' * (number != 1), font=_font(68), fill=PALE, anchor='ls')
    middle = 2220
    draw.text((middle, 250), 'LEVEL', font=_font(84), fill=PALE, anchor='ms')
    draw.text((middle, 760), str(level), font=_font(440), fill='white', anchor='ms')
    for n in range(5):
        x = middle + (n - 2) * 92
        draw.ellipse((x - 28, 862, x + 28, 918), fill=PALE if level != '?' and n < level else '#3d5f88')
    draw.text((middle, 1070), f'SEAT {seat}', font=_fit(f'SEAT {seat}', 84, 560), fill=PALE, anchor='ms')
    return _jpeg(image)


async def fan(name, seat, level, movies, friends, title):
    return await asyncio.to_thread(_fan, name, seat, level, movies, friends, title)
