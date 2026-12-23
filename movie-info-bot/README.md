# Movie info bot

Someone sends a movie name and gets the poster, story, rating, trailer and legal places to watch in India. It never sends movie files.

It is separate from the file bot in the main folder: it doesn't use its code, database or token. It runs on Cloudflare Workers' free plan and needs no database.

## What it needs

| Secret | Where it comes from |
|---|---|
| `BOT_TOKEN` | A **new** bot from [@BotFather](https://t.me/BotFather). Never use the token of a bot that is already running, because setup would disconnect that bot. |
| `TMDB_TOKEN` | A free key from [TMDB](https://www.themoviedb.org/settings/api) |
| `SETUP_KEY` | A long password you make up, letters and numbers only |

Add these as secrets in the Worker's settings on Cloudflare, never in the code. Then open `https://<worker address>/setup?key=<SETUP_KEY>` once.

## Commands

- Any text in a private chat: finds that movie
- `/movie name`: the same, for groups
- `/new`: new releases by language
- `/about`, `/help`

## Credits

This product uses the TMDB API but is not endorsed or certified by TMDB. Where-to-watch data is from JustWatch. TMDB's free key is for non-commercial use.

Tests: `npm test`
