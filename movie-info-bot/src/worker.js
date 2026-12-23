// Movie info bot for Telegram, for Cloudflare Workers (free plan).
// Someone sends a movie name and gets the poster, story, rating, trailer and
// legal places to watch. It never sends movie files.

// ---- Things you can change ----
const COUNTRY = "IN"; // country for release dates and "where to watch"
const LANGUAGES = [
  ["ml", "Malayalam"],
  ["hi", "Hindi"],
  ["ta", "Tamil"],
  ["te", "Telugu"],
  ["en", "English"],
];
const NEW_DAYS = 45; // how many days back /new looks

const HELP =
  "🎬 <b>Send me a movie name</b> and I'll send its poster, story, rating, trailer and where to watch it legally.\n\n" +
  "You can add the year too, like <code>Drishyam 2013</code>.\n\n" +
  "/new - new releases by language\n" +
  "/about - where the information comes from\n\n" +
  "In a group, write <code>/movie</code> and the name.";
const ABOUT =
  "This product uses the TMDB API but is not endorsed or certified by TMDB (themoviedb.org).\n" +
  "Where-to-watch information is from JustWatch.";

export default {
  async fetch(request, env) {
    if (!env.BOT_TOKEN || !env.SETUP_KEY || !env.TMDB_TOKEN) {
      return new Response("Add BOT_TOKEN, SETUP_KEY and TMDB_TOKEN in the Worker's settings first.", { status: 500 });
    }
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/setup") {
      if (url.searchParams.get("key") !== env.SETUP_KEY) {
        return new Response("Wrong setup key.", { status: 403 });
      }
      return setup(url.origin, env);
    }

    if (request.method === "POST" && url.pathname === "/webhook") {
      // Only Telegram knows this value, so nobody else can send fake messages.
      const secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token");
      if (secret !== (await webhookSecret(env))) {
        return new Response("Forbidden", { status: 403 });
      }
      try {
        await handleUpdate(await request.json(), env);
      } catch (error) {
        // Answer "ok" anyway, or Telegram would send the same message again and again.
        console.log("Update failed:", error.message);
      }
      return new Response("ok");
    }

    return new Response("Movie info bot is deployed.");
  },
};

async function setup(origin, env) {
  const me = await telegram(env, "getMe", {});
  if (!me.ok) return new Response(`Telegram did not accept BOT_TOKEN: ${me.description}`, { status: 500 });
  try {
    await tmdb(env, "configuration");
  } catch (error) {
    return new Response(`TMDB did not accept TMDB_TOKEN: ${error.message}`, { status: 500 });
  }
  const hook = await telegram(env, "setWebhook", {
    url: `${origin}/webhook`,
    secret_token: await webhookSecret(env),
    allowed_updates: ["message", "callback_query"],
  });
  if (!hook.ok) return new Response(`Could not connect the bot: ${hook.description}`, { status: 500 });
  await telegram(env, "setMyCommands", {
    commands: [
      { command: "movie", description: "Find a movie by name" },
      { command: "new", description: "New releases" },
      { command: "about", description: "Where the information comes from" },
      { command: "help", description: "How to use this bot" },
    ],
  });
  return new Response(`Connected! Send a movie name to @${me.result.username}.`);
}

// ---- Messages and buttons ----

async function handleUpdate(update, env) {
  if (update.callback_query) return handleButton(update.callback_query, env);
  const message = update.message;
  if (!message?.text || message.from?.is_bot) return;

  const text = message.text.trim();
  const command = text.match(/^\/(\w+)(?:@(\w+))?\s*([\s\S]*)$/);
  // In groups only commands are answered, so the bot stays out of normal chat.
  if (!command) {
    if (message.chat.type === "private") await reply(env, message, () => findMovie(env, message.chat.id, text));
    return;
  }

  const [, name, addressedTo, rest] = command;
  if (addressedTo) {
    const me = await telegram(env, "getMe", {});
    if (me.ok && me.result.username.toLowerCase() !== addressedTo.toLowerCase()) return;
  }
  switch (name.toLowerCase()) {
    case "start":
    case "help":
      return sendText(env, message.chat.id, HELP);
    case "about":
      return sendText(env, message.chat.id, ABOUT);
    case "new":
      return sendText(env, message.chat.id, "🆕 Which language?", languageButtons());
    case "movie":
      if (!rest.trim()) return sendText(env, message.chat.id, "Write the name after the command, like <code>/movie Drishyam</code>.");
      return reply(env, message, () => findMovie(env, message.chat.id, rest.trim()));
  }
}

async function handleButton(query, env) {
  await telegram(env, "answerCallbackQuery", { callback_query_id: query.id });
  const message = query.message;
  if (!message) return;
  const [kind, value] = (query.data ?? "").split(":");
  if (kind === "m" && /^\d+$/.test(value)) {
    await reply(env, message, () => sendMovie(env, message.chat.id, value));
  } else if (kind === "n" && LANGUAGES.some(([code]) => code === value)) {
    await reply(env, message, () => sendNew(env, message.chat.id, value));
  }
}

// Runs a lookup, and tells the person if the movie service has a problem.
async function reply(env, message, action) {
  try {
    await action();
  } catch (error) {
    console.log("Lookup failed:", error.message);
    await sendText(env, message.chat.id, "The movie service isn't answering now. Please try again in a minute.");
  }
}

// ---- Movies ----

async function findMovie(env, chatId, text) {
  const { title, year } = splitYear(text.slice(0, 100));
  let { results } = await tmdb(env, "search/movie", { query: title, year, region: COUNTRY });
  // The number may be part of the name, such as "Blade Runner 2049".
  if (!results.length && year) ({ results } = await tmdb(env, "search/movie", { query: text.slice(0, 100), region: COUNTRY }));
  if (!results.length) {
    return sendText(env, chatId, `I couldn't find <b>${escapeHtml(title)}</b>. Check the spelling, or try the English name.`);
  }
  await sendMovie(env, chatId, results[0].id, results.slice(1, 5));
}

async function sendMovie(env, chatId, id, others = []) {
  const movie = await tmdb(env, `movie/${id}`, { append_to_response: "videos,watch/providers" });
  const buttons = movieButtons(movie);
  for (const other of others) buttons.push([{ text: `🔎 ${label(other)}`, callback_data: `m:${other.id}` }]);
  const markup = { inline_keyboard: buttons };
  const caption = movieCaption(movie);

  if (movie.poster_path) {
    const sent = await telegram(env, "sendPhoto", {
      chat_id: chatId,
      photo: `https://image.tmdb.org/t/p/w500${movie.poster_path}`,
      caption,
      parse_mode: "HTML",
      reply_markup: markup,
    });
    if (sent.ok) return;
  }
  await sendText(env, chatId, caption, markup);
}

async function sendNew(env, chatId, language) {
  const today = new Date();
  const from = new Date(today.getTime() - NEW_DAYS * 86400000);
  const { results } = await tmdb(env, "discover/movie", {
    region: COUNTRY,
    with_original_language: language,
    "release_date.gte": day(from),
    "release_date.lte": day(today),
    with_release_type: "2|3|4", // cinema and online
    sort_by: "popularity.desc",
  });
  const name = LANGUAGES.find(([code]) => code === language)[1];
  if (!results.length) return sendText(env, chatId, `I found no new ${name} releases.`, languageButtons());
  await sendText(env, chatId, `🆕 <b>New in ${name}</b>\nTap a movie for details.`, {
    inline_keyboard: results.slice(0, 8).map((movie) => [{ text: label(movie), callback_data: `m:${movie.id}` }]),
  });
}

export function movieCaption(movie) {
  const facts = [];
  if (movie.vote_count) facts.push(`⭐ ${movie.vote_average.toFixed(1)}/10`);
  if (movie.runtime) facts.push(`⏱ ${Math.floor(movie.runtime / 60)}h ${movie.runtime % 60}m`);
  const genres = (movie.genres ?? []).slice(0, 3).map((genre) => genre.name).join(", ");

  const top = [`🎬 <b>${escapeHtml(cut(label(movie), 150))}</b>`];
  if (facts.length) top.push(facts.join("  "));
  if (genres) top.push(`🎭 ${escapeHtml(genres)}`);

  const story = movie.overview ? `\n${escapeHtml(cut(movie.overview, 450))}` : "\nNo story is available yet.";
  return [...top, story, `\n${whereToWatch(movie)}`].join("\n");
}

function whereToWatch(movie) {
  const here = movie["watch/providers"]?.results?.[COUNTRY];
  const names = (...kinds) => [
    ...new Set(kinds.flatMap((kind) => here?.[kind] ?? []).map((provider) => provider.provider_name)),
  ];
  const stream = names("flatrate", "free", "ads").slice(0, 5);
  const rent = names("rent", "buy").slice(0, 4);
  if (!stream.length && !rent.length) return "📺 No legal streaming found in India yet.";
  const lines = [];
  if (stream.length) lines.push(`📺 <b>Watch on:</b> ${escapeHtml(stream.join(", "))}`);
  if (rent.length) lines.push(`💳 <b>Rent or buy:</b> ${escapeHtml(rent.join(", "))}`);
  lines.push("<i>Source: JustWatch</i>");
  return lines.join("\n");
}

function movieButtons(movie) {
  const videos = (movie.videos?.results ?? []).filter((video) => video.site === "YouTube");
  const trailer =
    videos.find((video) => video.type === "Trailer" && video.official) ??
    videos.find((video) => video.type === "Trailer") ??
    videos.find((video) => video.type === "Teaser");
  const row = [];
  if (trailer) row.push({ text: "▶️ Trailer", url: `https://www.youtube.com/watch?v=${encodeURIComponent(trailer.key)}` });
  const watch = movie["watch/providers"]?.results?.[COUNTRY]?.link;
  if (watch) row.push({ text: "📺 Where to watch", url: watch });
  return row.length ? [row] : [];
}

function languageButtons() {
  const buttons = LANGUAGES.map(([code, name]) => ({ text: name, callback_data: `n:${code}` }));
  return { inline_keyboard: [buttons.slice(0, 3), buttons.slice(3)] };
}

// ---- Small helpers ----

export function splitYear(text) {
  const match = text.match(/^(.+?)\s*\(?((?:19|20)\d{2})\)?$/);
  return match ? { title: match[1].trim(), year: match[2] } : { title: text };
}

function label(movie) {
  const year = movie.release_date?.slice(0, 4);
  return year ? `${movie.title} (${year})` : movie.title;
}

function cut(text, length) {
  const letters = [...text];
  return letters.length > length ? `${letters.slice(0, length - 1).join("").trimEnd()}…` : text;
}

function day(date) {
  return date.toISOString().slice(0, 10);
}

function escapeHtml(text) {
  return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function sendText(env, chatId, text, markup) {
  return telegram(env, "sendMessage", {
    chat_id: chatId,
    text,
    parse_mode: "HTML",
    link_preview_options: { is_disabled: true },
    ...(markup && { reply_markup: markup }),
  });
}

async function telegram(env, method, body) {
  const response = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!result.ok) console.log(`Telegram ${method}:`, result.description);
  return result;
}

// TMDB_TOKEN can be TMDB's long "Read Access Token" or its short "API Key".
async function tmdb(env, path, params = {}) {
  const url = new URL(`https://api.themoviedb.org/3/${path}`);
  for (const [name, value] of Object.entries(params)) if (value) url.searchParams.set(name, value);
  const headers = { Accept: "application/json" };
  const token = env.TMDB_TOKEN.trim();
  if (token.startsWith("ey")) headers.Authorization = `Bearer ${token}`;
  else url.searchParams.set("api_key", token);
  const response = await fetch(url, { headers });
  if (!response.ok) throw new Error(`TMDB answered ${response.status}`);
  return response.json();
}

async function webhookSecret(env) {
  const bytes = new TextEncoder().encode(`${env.SETUP_KEY}:${env.BOT_TOKEN}`);
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(hash)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}
