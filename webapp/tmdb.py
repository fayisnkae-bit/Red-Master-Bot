"""Film details, pictures and trailer links from TMDB (themoviedb.org)."""
import logging
import re
from aiohttp import ClientSession, ClientTimeout
from .parse import alike, norm

logger = logging.getLogger(__name__)
API = 'https://api.themoviedb.org/3'
APP_LANGS = ('en', 'ml', 'hi', 'kn', 'te')
YOUTUBE_ID = re.compile(r'^[\w-]{11}$')


class TMDB:
    def __init__(self, key):
        self.key = key
        self.session = None

    async def get(self, path, **params):
        if self.session is None:
            self.session = ClientSession(timeout=ClientTimeout(total=20))
        headers = {}
        if self.key.startswith('eyJ'):
            headers['Authorization'] = f'Bearer {self.key}'
        else:
            params['api_key'] = self.key
        async with self.session.get(API + path, params=params, headers=headers) as response:
            if response.status == 404:
                return None
            if response.status != 200:
                # The address holds the key, so only the status goes into the logs.
                raise RuntimeError(f'TMDB answered {response.status}')
            return await response.json()

    async def close(self):
        if self.session:
            await self.session.close()

    async def options(self, title, year=None):
        """Films that may be the one named, for an admin to pick from."""
        params = {'query': title, 'include_adult': 'false'}
        if year:
            params['year'] = str(year)
        found = (await self.get('/search/movie', **params) or {}).get('results', [])
        if year and not found:
            params.pop('year')
            found = (await self.get('/search/movie', **params) or {}).get('results', [])
        return [{'id': f['id'], 'title': f.get('title') or '', 'original': f.get('original_title') or '',
                 'year': (f.get('release_date') or '')[:4], 'poster': f.get('poster_path') or '',
                 'lang': f.get('original_language') or ''} for f in found[:8]]

    async def match(self, title, year=None, langs=()):
        """The TMDB id of the named film, or None when it is not sure."""
        sure = []
        for f in await self.options(title, year):
            score = max(alike(title, f['title']), alike(title, f['original']))
            if year:
                if not f['year'] or abs(int(f['year']) - year) > 1 or score < 0.8:
                    continue
                score -= 0.05 * abs(int(f['year']) - year)
            elif norm(title) not in (norm(f['title']), norm(f['original'])):
                continue
            sure.append((score + (0.03 if f['lang'] in langs else 0), f['id']))
        if not sure or (not year and len(sure) > 1):
            return None
        return max(sure, key=lambda x: x[0])[1]

    async def details(self, film_id):
        f = await self.get(f'/movie/{int(film_id)}', append_to_response='videos,credits,release_dates,translations,images',
                           include_video_language='en,ml,hi,kn,te,ta,null', include_image_language='null')
        return self.shape(f) if f else None

    @staticmethod
    def shape(f):
        story = {'en': f.get('overview') or ''}
        for t in (f.get('translations') or {}).get('translations', []):
            text = (t.get('data') or {}).get('overview')
            if t.get('iso_639_1') in APP_LANGS and text:
                story[t['iso_639_1']] = text
        videos = [v for v in (f.get('videos') or {}).get('results', [])
                  if v.get('site') == 'YouTube' and v.get('type') in ('Trailer', 'Teaser') and YOUTUBE_ID.match(v.get('key') or '')]
        videos.sort(key=lambda v: (v['type'] != 'Trailer', not v.get('official'), v.get('iso_639_1') != f.get('original_language')))
        dates = {}
        for country in (f.get('release_dates') or {}).get('results', []):
            if country.get('iso_3166_1') == 'IN':
                for d in country.get('release_dates', []):
                    kind = {3: 'cinema', 4: 'ott'}.get(d.get('type'))
                    day = (d.get('release_date') or '')[:10]
                    if kind and day and (kind not in dates or day < dates[kind]):
                        dates[kind] = day
        scenes = [b['file_path'] for b in (f.get('images') or {}).get('backdrops', []) if b.get('file_path')]
        backdrop = f.get('backdrop_path') or (scenes[0] if scenes else '')
        return {
            'tmdb': f['id'], 'title': f.get('title') or '', 'year': int((f.get('release_date') or '0')[:4] or 0) or None,
            'lang': f.get('original_language') or '', 'poster': f.get('poster_path') or '', 'backdrop': backdrop,
            'scenes': [s for s in scenes if s != backdrop][:5], 'genres': [g['id'] for g in f.get('genres', [])],
            'runtime': f.get('runtime') or 0, 'rating': round(f.get('vote_average') or 0, 1) if f.get('vote_count') else 0,
            'story': story, 'cast': [c['name'] for c in (f.get('credits') or {}).get('cast', [])[:6]],
            'trailer': videos[0]['key'] if videos else '', 'cinema': dates.get('cinema', ''), 'ott': dates.get('ott', ''),
        }
