import test from "node:test";
import assert from "node:assert/strict";
import worker, { movieCaption, splitYear } from "../src/worker.js";

const env = { BOT_TOKEN: "1:test", SETUP_KEY: "key", TMDB_TOKEN: "short" };
const MOVIE = {
  id: 7, title: "Tom & <Jerry>", release_date: "2013-12-19", vote_average: 8.25, vote_count: 10, runtime: 160,
  genres: [{ name: "Drama" }], overview: "&".repeat(2000), poster_path: "/p.jpg",
  videos: { results: [{ site: "YouTube", type: "Teaser", key: "t" }, { site: "YouTube", type: "Trailer", official: true, key: "abc" }] },
  "watch/providers": { results: { IN: { link: "https://www.themoviedb.org/movie/7/watch", flatrate: [{ provider_name: "Hotstar" }] } } },
};

function mock({ search = [MOVIE, { id: 8, title: "Other" }], tmdbStatus = 200, photoOk = true } = {}) {
  const sent = [], looked = [];
  globalThis.fetch = async (input, options) => {
    const url = new URL(input);
    if (url.host === "api.telegram.org") {
      const method = url.pathname.split("/").pop();
      sent.push({ method, ...JSON.parse(options.body) });
      const ok = method !== "sendPhoto" || photoOk;
      return Response.json({ ok, description: ok ? undefined : "bad photo", result: { username: "TestBot" } });
    }
    assert.equal(url.host, "api.themoviedb.org");
    looked.push(url);
    if (tmdbStatus !== 200) return new Response("{}", { status: tmdbStatus });
    if (url.pathname.endsWith("/movie/7") || url.pathname.endsWith("/movie/8")) return Response.json(MOVIE);
    return Response.json({ results: typeof search === "function" ? search(url) : search });
  };
  return { sent, looked };
}

async function connect() {
  const calls = mock();
  const response = await worker.fetch(new Request("https://w.dev/setup?key=key"), env);
  assert.equal(response.status, 200);
  return calls.sent.find((call) => call.method === "setWebhook").secret_token;
}

async function send(update, secret) {
  return worker.fetch(new Request("https://w.dev/webhook", {
    method: "POST", body: JSON.stringify(update), headers: { "X-Telegram-Bot-Api-Secret-Token": secret },
  }), env);
}
const say = (text, type = "private") => ({ message: { text, chat: { id: 5, type }, from: { id: 1 } } });

test("setup and webhook refuse wrong keys", async () => {
  mock();
  assert.equal((await worker.fetch(new Request("https://w.dev/setup?key=no"), env)).status, 403);
  assert.equal((await send(say("x"), "no")).status, 403);
});

test("a movie name gives poster, trailer, watch link and other matches", async () => {
  const secret = await connect();
  const { sent } = mock();
  await send(say("drishyam"), secret);
  assert.equal(sent.length, 1);
  const [photo] = sent;
  assert.equal(photo.method, "sendPhoto");
  assert.match(photo.caption, /Tom &amp; &lt;Jerry&gt; \(2013\)/);
  assert.match(photo.caption, /Hotstar/);
  const buttons = photo.reply_markup.inline_keyboard.flat();
  assert.ok(buttons.some((b) => b.url === "https://www.youtube.com/watch?v=abc"));
  assert.ok(buttons.some((b) => b.callback_data === "m:8"));
});

test("caption stays inside Telegram's 1024 visible letters", () => {
  const visible = movieCaption(MOVIE).replace(/<[^>]+>/g, "").replace(/&(amp|lt|gt);/g, "x");
  assert.ok(visible.length <= 1024, String(visible.length));
});

test("falls back to text when the poster fails", async () => {
  const secret = await connect();
  const { sent } = mock({ photoOk: false });
  await send(say("drishyam"), secret);
  assert.deepEqual(sent.map((c) => c.method), ["sendPhoto", "sendMessage"]);
});

test("a year narrows the search, and is retried as part of the name", async () => {
  assert.deepEqual(splitYear("Drishyam (2013)"), { title: "Drishyam", year: "2013" });
  assert.deepEqual(splitYear("2012"), { title: "2012" });
  const secret = await connect();
  const { looked, sent } = mock({ search: (url) => (url.searchParams.get("year") ? [] : [MOVIE]) });
  await send(say("Blade Runner 2049"), secret);
  assert.equal(looked[1].searchParams.get("query"), "Blade Runner 2049");
  assert.equal(sent[0].method, "sendPhoto");
});

test("groups: normal chat is ignored, /movie works, other bots' commands are ignored", async () => {
  const secret = await connect();
  const { sent } = mock();
  await send(say("hello all", "supergroup"), secret);
  assert.equal(sent.length, 0);
  await send(say("/movie@OtherBot drishyam", "supergroup"), secret);
  assert.ok(!sent.some((c) => c.method === "sendPhoto"));
  await send(say("/movie@TestBot drishyam", "supergroup"), secret);
  assert.ok(sent.some((c) => c.method === "sendPhoto"));
});

test("not found and service trouble both get an answer", async () => {
  const secret = await connect();
  let calls = mock({ search: [] });
  await send(say("zzzz"), secret);
  assert.match(calls.sent[0].text, /couldn't find/);
  calls = mock({ tmdbStatus: 500 });
  assert.equal((await send(say("drishyam"), secret)).status, 200);
  assert.match(calls.sent[0].text, /try again/);
});

test("/new shows languages, then movies", async () => {
  const secret = await connect();
  const { sent, looked } = mock();
  await send(say("/new"), secret);
  assert.equal(sent[0].reply_markup.inline_keyboard.flat().length, 5);
  await send({ callback_query: { id: "1", data: "n:ml", message: { chat: { id: 5 } } } }, secret);
  assert.equal(looked[0].searchParams.get("with_original_language"), "ml");
  assert.equal(sent.at(-1).reply_markup.inline_keyboard[0][0].callback_data, "m:7");
});
