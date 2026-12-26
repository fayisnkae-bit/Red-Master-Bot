"""Pictures made for one person or one film: the ticket with a seat number, and film banners."""
import asyncio
import io
from functools import lru_cache
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
from .ui import PICTURES

FONT = str(PICTURES / 'oswald-bold.ttf')
SEAT = (1043, 313, 230)  # Centre and widest size of the number on ticket.jpg
W, H = 1280, 621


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


def _fit(text, size, width, least=28):
    while size > least and _font(size).getlength(text) > width:
        size -= 4
    return _font(size)


def _jpeg(image):
    out = io.BytesIO()
    image.convert('RGB').save(out, 'JPEG', quality=86)
    return out.getvalue()


def _ticket(seat):
    image = Image.open(PICTURES / 'ticket.jpg').convert('RGB')
    x, y, width = SEAT
    layer = Image.new('RGBA', (320, 220))
    ImageDraw.Draw(layer).text((160, 110), seat, font=_fit(seat, 132, width), fill='#2f8fe6', anchor='mm')
    layer = layer.rotate(3, Image.BICUBIC)
    image.paste(layer, (x - 160, y - 110), layer)
    return _jpeg(image)


def _missing(line):
    image = Image.open(PICTURES / 'missing.jpg').convert('RGB')
    font = _fit(line, 52, 900, 40)
    while font.getlength(line) > 900:
        line = line[:-2].rstrip('… ') + '…'
    ImageDraw.Draw(image).text((74, 374), line, font=font, fill='#d5dae3', anchor='lm')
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
        if len(lines) <= 2 and all(_font(size).getlength(x) <= width for x in lines) or size <= 44:
            return lines[:2], _font(size)
        size -= 6


def _banner(title, under, body):
    image = None
    if body:
        try:
            poster = ImageOps.exif_transpose(Image.open(io.BytesIO(body))).convert('RGB')
            if poster.width > poster.height:
                right = ImageOps.fit(poster, (900, H), Image.LANCZOS, centering=(.5, .3))
                image = Image.new('RGB', (W, H), '#06080c')
                image.paste(right, (W - 900, 0))
            else:
                image = ImageOps.fit(poster, (W, H), Image.BICUBIC).filter(ImageFilter.GaussianBlur(34))
                image = ImageEnhance.Brightness(image).enhance(.5)
        except Exception:
            image = body = None
    if image is None:
        image, body = Image.open(PICTURES / 'blank.jpg').convert('RGB').resize((W, H)), None
    else:
        shade = Image.linear_gradient('L').rotate(270).resize((760, H))  # Dark on the left, clear on the right
        if poster.width > poster.height:
            image.paste('#06080c', (W - 900, 0), shade)
        else:
            image.paste('#06080c', (0, 0), shade)
            tall = ImageOps.fit(poster, (380, 561), Image.LANCZOS, centering=(.5, .3))
            mask = Image.new('L', tall.size)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, 379, 560), 26, fill=255)
            image.paste(tall, (W - 380 - 60, 30), mask)
    logo = Image.open(PICTURES / 'logo.png')
    image.paste(logo, (62, 50), logo)
    draw = ImageDraw.Draw(image)
    y = H - 70
    if can_write(under):
        draw.text((70, y), under, font=_font(48), fill='#d5dae3', anchor='ls')
        y -= 78
    if can_write(title):
        lines, font = _lines(title.upper(), 140, 700)
        for line in reversed(lines):
            draw.text((66, y), line, font=font, fill='white', anchor='ls')
            y -= int(font.size * 1.12)
    return _jpeg(image)


async def ticket(number):
    return await asyncio.to_thread(_ticket, f'M{number}')


async def missing(line):
    return await asyncio.to_thread(_missing, line) if can_write(line) else None


async def banner(title, year, body=None):
    return await asyncio.to_thread(_banner, title or '', str(year or ''), body)
