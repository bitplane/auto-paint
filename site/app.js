"use strict";

const EFFORTS = ["low", "medium", "high", "xhigh", "max"];

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key === "class") node.className = value;
    else if (key in node && !key.includes("-")) node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child !== null && child !== undefined && child !== false) node.append(child);
  }
  return node;
}

// The part of a run's link after the model id: its effort, or "run" for a model with no effort settings.
function runKey(run) {
  return run.effort || "run";
}

function effortName(effort) {
  if (!effort) return "Run";
  return effort === "xhigh" ? "XHigh" : effort[0].toUpperCase() + effort.slice(1);
}

function duration(seconds) {
  if (seconds === undefined) return "—";
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = String(total % 60).padStart(2, "0");
  return hours ? `${hours}h ${String(minutes).padStart(2, "0")}m` : `${minutes}m ${secs}s`;
}

function money(usd) {
  if (usd === undefined) return "—";
  return "$" + usd.toFixed(usd >= 1 ? 2 : 3);
}

function ordinal(n) {
  const endings = ["th", "st", "nd", "rd"];
  const last = n % 100;
  return n + (endings[(last - 20) % 10] || endings[last] || endings[0]);
}

function count(value) {
  return value === undefined ? "—" : value.toLocaleString("en-US");
}

function month(iso) {
  return new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
}

function day(iso) {
  return iso ? new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "—";
}

// Each picture links to the video it's in, at the second its run starts. Many pictures share a video.
function videoAt(run) {
  if (!run.video) return null;
  const url = new URL(run.video);
  if (run.video_seconds) url.searchParams.set("t", run.video_seconds);
  return url.href;
}

// A tile is a button that opens the picture, with a link under it to watch the run being drawn.
function withVideo(button, run) {
  const video = videoAt(run);
  return el("div", { class: "cell" }, button,
    video ? el("a", { class: "watch-link", href: video, target: "_blank", rel: "noopener" }, "▶ Watch it draw") : null);
}

// The maker's logo, or nothing for a maker without one. The name always sits beside it, so it's decoration.
function logo(maker, size) {
  const src = makerInfo[maker]?.logo;
  return src ? el("img", { class: "logo", src, alt: "", width: size, height: size }) : null;
}

function sum(runs, key) {
  return runs.some((run) => run[key] === undefined) ? undefined : runs.reduce((total, run) => total + run[key], 0);
}

function summarise(model) {
  const scored = model.runs.filter((run) => run.score !== undefined);
  return {
    score: scored.length ? scored.reduce((total, run) => total + run.score, 0) / scored.length : undefined,
    time: sum(model.runs, "elapsed_seconds"),
    cost: sum(model.runs, "cost_usd"),
  };
}

function sortedRuns(model) {
  const rank = (run) => (EFFORTS.includes(run.effort) ? EFFORTS.indexOf(run.effort) : EFFORTS.length);
  return [...model.runs].sort((a, b) => rank(a) - rank(b));
}

let models = [];
let makerInfo = {};  // Maker name to {logo}, from results.json.
let sortKey = "default";
let ascending = false;
const closed = new Set();
let pageRuns = [];  // Every [model, run] pair in the order the page shows them, for arrow-key browsing.
let browse = null;  // The list the open picture was opened from: pageRuns, or the best pictures in order.
let current = null;
// People's ranking (ranking.json) and the AI judges' (ranking-models.json), kept apart: either may be missing.
const rankings = { people: null, models: null };
const placesBy = { people: new Map(), models: new Map() };  // Picture path to its {place, low, high}, per ranking.
let rankedBy = "people";  // Which ranking the best pictures and the Best place column follow.
let ranking = null;  // rankings[rankedBy].
let ranked = new Map();  // placesBy[rankedBy].
let showAllBest = false;
// A mismatch's closing line is the reviewer's description, read out in place of the joke.
const MISMATCH = "Not what it meant to draw: that's what the reviewer saw instead.";
const BEST_SHOWN = 20;  // Four rows of five at full width.

const SORTS = {
  name: (model) => model.name.toLowerCase(),
  maker: (model) => `${model.maker} ${model.name}`.toLowerCase(),
  score: (model) => model.summary.score ?? -1,
  place: (model) => model.summary.place ?? Infinity,
  time: (model) => model.summary.time ?? Infinity,
  cost: (model) => model.summary.cost ?? Infinity,
  released: (model) => model.released ?? "",
  date: (model) => model.date,
};

function compare(x, y) {
  return x < y ? -1 : x > y ? 1 : 0;
}

// The version number in a model's name, such as [6, 3] for "GPT-6.3 Astra".
function version(model) {
  return (model.name.match(/\d+(?:\.\d+)*/) || ["0"])[0].split(".").map(Number);
}

function newerFirst(a, b) {
  const x = version(a), y = version(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if ((x[i] ?? 0) !== (y[i] ?? 0)) return (y[i] ?? 0) - (x[i] ?? 0);
  }
  return 0;
}

// Default order: makers by their most recent test, then each maker's flagship line first, newest version first.
function defaultOrder(list) {
  const latest = new Map();
  for (const model of list) {
    if (!latest.has(model.maker) || model.date > latest.get(model.maker)) latest.set(model.maker, model.date);
  }
  return [...list].sort((a, b) =>
    compare(latest.get(b.maker), latest.get(a.maker)) || compare(a.maker, b.maker) ||
    (a.tier ?? 99) - (b.tier ?? 99) || newerFirst(a, b) || compare(a.name, b.name));
}

function render() {
  const key = SORTS[sortKey];
  const order = sortKey === "default" ? defaultOrder(models) : [...models].sort((a, b) =>
    compare(key(a), key(b)) * (ascending ? 1 : -1) || compare(b.date, a.date) || compare(a.name.toLowerCase(), b.name.toLowerCase()));
  document.getElementById("default-order").hidden = sortKey === "default";

  for (const button of document.querySelectorAll("th button")) {
    if (button.dataset.sort === sortKey) button.setAttribute("aria-sort", ascending ? "ascending" : "descending");
    else button.removeAttribute("aria-sort");
  }

  document.getElementById("place-head").hidden = !ranking;
  document.querySelector("#summary tbody").replaceChildren(...order.map((model) => el("tr", {},
    el("td", {}, el("a", { href: `#${model.id}` }, model.name),
      model.runs.length === EFFORTS.length ? null : el("span", { class: "note" }, ` (${model.runs.length} runs)`)),
    el("td", { class: "maker" }, logo(model.maker, 16), model.maker),
    ranking ? el("td", { class: "num" }, model.summary.place === undefined ? "—" : ordinal(model.summary.place)) : null,
    el("td", { class: "num" }, model.summary.score === undefined ? "—" : model.summary.score.toFixed(1)),
    el("td", { class: "num" }, duration(model.summary.time)),
    el("td", { class: "num" }, money(model.summary.cost)),
    el("td", { class: "num" }, day(model.released)),
    el("td", { class: "num" }, month(model.date)),
  )));

  // Group by maker. Each maker sits where its first model falls in the current sort.
  const makers = new Map();
  for (const model of order) {
    if (!makers.has(model.maker)) makers.set(model.maker, []);
    makers.get(model.maker).push(model);
  }
  pageRuns = [...makers.values()].flat().flatMap((model) => sortedRuns(model).map((run) => [model, run]));
  document.getElementById("models").replaceChildren(...[...makers].map(([maker, group]) => {
    const section = el("details", { class: "provider", open: !closed.has(maker) },
      el("summary", {},
        logo(maker, 24),
        el("span", { class: "provider-name" }, maker),
        el("span", { class: "provider-meta" },
          `${group.length} ${group.length === 1 ? "model" : "models"}`)),
      group.map(modelWindow));
    section.addEventListener("toggle", () => {
      if (section.open) closed.delete(maker);
      else closed.add(maker);
    });
    return section;
  }));
}

// The pictures people have ranked, best first, as [model, run, place] for those still on the site.
function bestRuns() {
  const byImage = new Map(models.flatMap((model) => model.runs.map((run) => [run.image, [model, run]])));
  return (ranking?.pictures || []).filter((entry) => byImage.has(entry.image))
    .map((entry) => [...byImage.get(entry.image), entry]);
}

// Point the page at one ranking, and give each model the place of its best picture in it.
function useRanking(which) {
  rankedBy = rankings[which] ? which : "people";
  ranking = rankings[rankedBy];
  ranked = placesBy[rankedBy];
  for (const model of models) {
    const places = model.runs.map((run) => ranked.get(run.image)?.place).filter((place) => place !== undefined);
    if (places.length) model.summary.place = Math.min(...places);
    else delete model.summary.place;
  }
  for (const button of document.querySelectorAll("#best-by button")) {
    button.setAttribute("aria-pressed", String(button.dataset.by === rankedBy));
    button.hidden = !rankings[button.dataset.by];
  }
  document.getElementById("best-by").hidden = !(rankings.people && rankings.models);
  document.getElementById("place-head").querySelector("button").title = rankedBy === "people"
    ? "Where the model's best picture is in the people's ranking"
    : "Where the model's best picture is in the AI judges' ranking";
}

function renderBest() {
  const best = bestRuns();
  const section = document.getElementById("best");
  section.hidden = best.length === 0;
  if (!best.length) return;
  const unranked = models.reduce((total, model) => total + model.runs.length, 0) - best.length;
  const who = rankedBy === "people"
    ? `Ranked by ${ranking.judges === 1 ? "1 person" : `${ranking.judges} people`} picking favourites from grids of pictures, `
    : `Ranked by ${ranking.judges === 1 ? "an AI model" : `${ranking.judges} AI models`} (${ranking.names.join(", ")}) ` +
      "shown the same grids a person sees, with only what each picture was meant to be: never which model drew it. ";
  document.getElementById("best-intro").replaceChildren(
    who, `${count(ranking.grids)} grids so far. `,
    "The range under each place is how sure the ranking is: a picture marked 12th, 8th–17th could really be anywhere from 8th to 17th. ",
    unranked ? `${unranked} newer ${unranked === 1 ? "picture hasn't" : "pictures haven't"} been ranked yet. ` : "",
    ...(rankedBy === "people" ? [el("a", { href: "https://github.com/bitplane/auto-paint/blob/master/RANKING.md" }, "Add your own picks"), "."] : []));
  const shown = showAllBest ? best : best.slice(0, BEST_SHOWN);
  document.getElementById("best-runs").replaceChildren(...shown.map(([model, run, entry]) => bestTile(model, run, entry, best)));
  const more = document.getElementById("best-all");
  more.hidden = best.length <= BEST_SHOWN;
  more.textContent = showAllBest ? `Show the top ${BEST_SHOWN}` : `Show all ${best.length}`;
}

function placeRange(entry) {
  return entry.low === entry.high ? ordinal(entry.low) : `${ordinal(entry.low)}–${ordinal(entry.high)}`;
}

function bestTile(model, run, entry, best) {
  const button = el("button", { class: "tile", type: "button" },
    el("span", { class: "frame" },
      el("img", { src: run.image, alt: run.subject || "", width: 720, height: 480, loading: "lazy" })),
    el("span", { class: "caption" },
      el("span", { class: "place" }, ordinal(entry.place)),
      el("span", { class: "range", title: "Where it could really be" }, placeRange(entry))),
    el("span", { class: "model-name" }, run.effort ? `${model.name}, ${effortName(run.effort).toLowerCase()}` : model.name),
    el("span", { class: "subject" }, run.subject || ""));
  button.addEventListener("click", () => {
    browse = best.map(([bestModel, bestRun]) => [bestModel, bestRun]);
    history.replaceState(null, "", `#${model.id}/${runKey(run)}`);
    openRun(model, run);
  });
  return withVideo(button, run);
}

function setAllOpen(open) {
  for (const section of document.querySelectorAll("details.provider")) section.open = open;
}

function modelWindow(model) {
  const { time, cost } = model.summary;
  return el("section", { class: "window model", id: model.id, "aria-labelledby": `${model.id}-title` },
    el("h2", { class: "titlebar" },
      el("span", { id: `${model.id}-title` }, model.name),
      el("span", { class: "meta" }, model.released
        ? `${model.maker} · released ${day(model.released)} · tested ${month(model.date)}`
        : `${model.maker} · tested ${month(model.date)}`)),
    el("div", { class: "pane" },
      el("p", { class: "summary-line" },
        "Total time ", el("strong", {}, duration(time)),
        " · total cost ", el("strong", {}, money(cost))),
      el("div", { class: "runs" }, sortedRuns(model).map((run) => tile(model, run)))));
}

function tile(model, run) {
  const button = el("button", { class: "tile", type: "button" },
    el("span", { class: "frame" },
      el("img", { src: run.image, alt: run.subject || "", width: 720, height: 480, loading: "lazy" })),
    el("span", { class: "caption" },
      el("span", { class: "effort" }, effortName(run.effort)),
      el("span", { class: "score", title: "The model's rating of its own picture" },
        run.score === undefined ? "" : `rates it ${run.score}/10`)),
    el("span", { class: "subject" }, run.subject || ""),
    run.comment ? el("span", { class: "comment", title: run.mismatch ? MISMATCH : null }, `“${run.comment}”`) : null,
    el("span", { class: "stats" }, `${duration(run.elapsed_seconds)} · ${money(run.cost_usd)}`));
  button.addEventListener("click", () => {
    browse = pageRuns;
    history.replaceState(null, "", `#${model.id}/${runKey(run)}`);
    openRun(model, run);
  });
  return withVideo(button, run);
}

// The list the arrow keys move through: the one the picture was opened from, if it's in it.
function browsing() {
  const list = browse || pageRuns;
  return list.some(([model, run]) => model === current[0] && run === current[1]) ? list : pageRuns;
}

function step(offset) {
  const list = browsing();
  const index = list.findIndex(([model, run]) => model === current[0] && run === current[1]);
  const next = list[(index + offset + list.length) % list.length];
  history.replaceState(null, "", `#${next[0].id}/${runKey(next[1])}`);
  openRun(...next);
}

// Starts loading the drawings either side of this one, so browsing with the arrows doesn't wait.
function preloadNeighbours() {
  const list = browsing();
  const index = list.findIndex(([model, run]) => model === current[0] && run === current[1]);
  for (const offset of [-1, 1]) {
    const [, run] = list[(index + offset + list.length) % list.length];
    new Image().src = run.image;
  }
}

function openRun(model, run) {
  current = [model, run];
  const dialog = document.getElementById("run");
  const tokens = run.tokens || {};
  const judge = run.judge || {};
  const notes = [
    tokens.cached !== undefined ? `${count(tokens.cached)} cached` : null,
    tokens.written ? `${count(tokens.written)} written` : null,
  ].filter(Boolean).join(", ");
  const video = videoAt(run);
  const placeIn = (which) => {
    const entry = placesBy[which].get(run.image);
    return entry ? `${ordinal(entry.place)} of ${rankings[which].pictures.length}` +
      (entry.low === entry.high ? "" : ` (somewhere ${placeRange(entry)})`) : null;
  };
  const peoplePlace = placeIn("people");
  const modelsPlace = placeIn("models");

  document.getElementById("run-title").textContent = run.effort ? `${model.name}, ${effortName(run.effort).toLowerCase()} effort` : model.name;
  dialog.querySelector(".run-body").replaceChildren(...[
    el("span", { class: "frame" }, el("img", { src: run.image, alt: run.subject || "", width: 720, height: 480 })),
    el("h3", {}, run.subject || "Untitled"),
    run.category ? el("p", { class: "category" }, run.category) : null,
    run.comment ? el("blockquote", {}, run.comment) : null,
    run.comment && run.mismatch ? el("p", { class: "mismatch" }, MISMATCH) : null,
    el("dl", {},
      peoplePlace ? [el("dt", {}, "People's ranking"), el("dd", {}, peoplePlace)] : null,
      modelsPlace ? [el("dt", {}, "AI judges' ranking"), el("dd", {}, modelsPlace)] : null,
      el("dt", {}, "Self-rating"), el("dd", {}, run.score === undefined ? "—" : `${run.score}/10`),
      judge.description ? [el("dt", {}, "It sees"), el("dd", {}, judge.description)] : null,
      judge.strength ? [el("dt", {}, "Strength"), el("dd", {}, judge.strength)] : null,
      judge.flaw ? [el("dt", {}, "Flaw"), el("dd", {}, `${judge.flaw} (${judge.flaw_severity || "unrated"})`)] : null,
      el("dt", {}, "Wall-clock time"), el("dd", {}, duration(run.elapsed_seconds)),
      el("dt", {}, run.cost_label || "Estimated API cost"), el("dd", {}, money(run.cost_usd)),
      el("dt", {}, "Input tokens"), el("dd", {}, count(tokens.input) + (notes ? ` (${notes})` : "")),
      el("dt", {}, "Output tokens"), el("dd", {},
        count(tokens.output) + (tokens.reasoning !== undefined ? ` (${count(tokens.reasoning)} reasoning)` : "")),
      el("dt", {}, "Paintrs"), el("dd", {}, model.paintrs_version),
      el("dt", {}, "Command"), el("dd", {}, el("code", {}, run.command))),
    video ? el("p", { class: "watch" }, el("a", { href: video, target: "_blank", rel: "noopener" }, "▶ Watch it draw")) : null,
  ].filter(Boolean));
  if (!dialog.open) dialog.showModal();
  preloadNeighbours();
  dialog.scrollTop = 0;
}

// The page's tabs. Each has its own address; a model's or a picture's address opens Models.
const TABS = ["ranking", "models", "dropped"];
let currentTab = "ranking";

function showTab(tab) {
  currentTab = tab;
  if (tab === "dropped") loadDropped();
  for (const part of document.querySelectorAll("[data-tab]")) {
    if (part.getAttribute("role") === "tab") {
      part.setAttribute("aria-selected", String(part.dataset.tab === tab));
    } else {
      part.hidden = part.dataset.tab !== tab;
    }
  }
}

// The Dropped tab: loaded the first time it's opened, since most visitors never will.
let droppedLoading = null;

function loadDropped() {
  droppedLoading ??= fetch("dropped.json")
    .then((response) => {
      if (!response.ok) throw new Error(`dropped.json: HTTP ${response.status}`);
      return response.json();
    })
    .then((data) => document.getElementById("dropped").replaceChildren(...data.models.map(droppedWindow)))
    .catch((error) => {
      document.getElementById("dropped").replaceChildren(el("p", { class: "loading" }, `Could not load: ${error.message}`));
    });
}

function droppedWindow(model) {
  return el("section", { class: "window model", id: `dropped-${model.id}`, "aria-labelledby": `dropped-${model.id}-title` },
    el("h2", { class: "titlebar" },
      el("span", { id: `dropped-${model.id}-title` }, model.name),
      el("span", { class: "meta" }, `${model.maker} · ${model.via} · dropped ${day(model.dropped)}`)),
    el("div", { class: "pane" },
      el("p", { class: "dropped-why" }, logo(model.maker, 20), model.why),
      ...model.runs.map((run) => droppedRun(model, run))));
}

function droppedRun(model, run) {
  const heading = [run.effort ? `${effortName(run.effort)} effort` : "Default effort",
    run.attempt > 1 ? `, try ${run.attempt}` : "", run.subject ? `: ${run.subject}` : ""].join("");
  const speaker = (line) => ({
    model: model.name,
    reviewer: `${model.name}, shown it blind`,
    provider: line.name,
    harness: "auto-paint",
  })[line.who];
  return el("article", { class: `scene${run.image ? "" : " no-picture"}${run.counted ? " counted" : ""}` },
    run.image ? el("span", { class: "frame" },
      el("img", { src: run.image, alt: run.subject || "", width: 720, height: 480, loading: "lazy" })) : null,
    el("div", { class: "dialogue" },
      el("h3", {}, heading),
      // A speaker's name only where the speaker changes, as in a script.
      ...run.lines.map((line, i) => line.who === "stage"
        ? el("p", { class: "stage" }, `(${line.text}.)`)
        : el("p", { class: `line ${line.who}` },
          speaker(line) === speaker(run.lines[i - 1] || {}) ? null : [el("b", {}, speaker(line)), " "], line.text))));
}

function showHash() {
  const [id, effort] = decodeURIComponent(location.hash.slice(1)).split("/");
  if (!id || TABS.includes(id)) {
    if (document.getElementById("run").open) document.getElementById("run").close();
    if (currentTab !== (id || "ranking")) window.scrollTo(0, 0);
    showTab(id || "ranking");
    return;
  }
  const model = models.find((candidate) => candidate.id === id);
  if (!model) return;
  showTab("models");
  const section = document.getElementById(model.id).closest("details");
  if (section) section.open = true;
  const run = model.runs.find((candidate) => runKey(candidate) === effort);
  if (run) openRun(model, run);
  else document.getElementById(model.id).scrollIntoView();
}

// Draws a Windows 98 scrollbar beside a scrolling view and keeps the two in step.
function win98Scrollbar(view, bar) {
  const track = bar.querySelector(".track");
  const thumb = bar.querySelector(".thumb");
  const line = 34;
  const range = () => view.scrollHeight - view.clientHeight;

  function update() {
    bar.hidden = range() <= 1;
    if (bar.hidden) return;
    const size = Math.max(16, track.clientHeight * view.clientHeight / view.scrollHeight);
    thumb.style.height = `${size}px`;
    thumb.style.top = `${(track.clientHeight - size) * view.scrollTop / range()}px`;
  }

  // Act once on press, then repeat while held, the way Windows scroll buttons do.
  function repeating(target, action) {
    target.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      action(event);
      let timer = setTimeout(function again() { action(event); timer = setTimeout(again, 50); }, 400);
      const stop = () => {
        clearTimeout(timer);
        removeEventListener("pointerup", stop);
        removeEventListener("pointercancel", stop);
      };
      addEventListener("pointerup", stop);
      addEventListener("pointercancel", stop);
    });
  }
  repeating(bar.querySelector(".up"), () => view.scrollBy(0, -line));
  repeating(bar.querySelector(".down"), () => view.scrollBy(0, line));
  // Clicking the track pages towards the pointer and stops once the thumb reaches it.
  repeating(track, (event) => {
    const box = thumb.getBoundingClientRect();
    const page = view.clientHeight - line;
    if (event.clientY < box.top) view.scrollBy(0, -page);
    else if (event.clientY > box.bottom) view.scrollBy(0, page);
  });

  thumb.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    thumb.setPointerCapture(event.pointerId);
    const startY = event.clientY;
    const startTop = view.scrollTop;
    const move = (moved) => {
      const free = track.clientHeight - thumb.offsetHeight;
      if (free > 0) view.scrollTop = startTop + (moved.clientY - startY) * range() / free;
    };
    thumb.addEventListener("pointermove", move);
    thumb.addEventListener("lostpointercapture", () => thumb.removeEventListener("pointermove", move), { once: true });
  });

  view.addEventListener("scroll", update);
  const resized = new ResizeObserver(update);
  resized.observe(view);
  resized.observe(view.firstElementChild);
  update();
}

function setup() {
  win98Scrollbar(document.getElementById("summary-view"), document.querySelector(".table-pane .vscroll"));
  const dialog = document.getElementById("run");
  dialog.querySelector(".close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    if (!location.hash.includes("/")) return;
    if (currentTab !== "models") {
      history.replaceState(null, "", `#${currentTab}`);
      return;
    }
    const id = location.hash.split("/")[0];
    history.replaceState(null, "", id);
    document.getElementById(id.slice(1))?.scrollIntoView({ block: "nearest" });
  });
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      step(event.key === "ArrowRight" ? 1 : -1);
    }
  });

  for (const button of document.querySelectorAll("th button")) {
    button.addEventListener("click", () => {
      const key = button.dataset.sort;
      ascending = key === sortKey ? !ascending : ["name", "maker", "place", "time", "cost"].includes(key);
      sortKey = key;
      render();
    });
  }

  document.getElementById("expand-all").addEventListener("click", () => setAllOpen(true));
  document.getElementById("collapse-all").addEventListener("click", () => setAllOpen(false));
  document.getElementById("best-all").addEventListener("click", () => {
    showAllBest = !showAllBest;
    renderBest();
    if (!showAllBest) document.getElementById("best").scrollIntoView({ block: "nearest" });
  });
  for (const button of document.querySelectorAll("#best-by button")) {
    button.addEventListener("click", () => {
      useRanking(button.dataset.by);
      render();
      renderBest();
    });
  }
  document.getElementById("default-order").addEventListener("click", () => {
    sortKey = "default";
    render();
  });
  window.addEventListener("hashchange", showHash);

  // The rankings are optional: until someone has ranked the pictures there's no ranking file.
  const optional = (path) => fetch(path).then((response) => (response.ok ? response.json() : null)).catch(() => null);
  const people = optional("ranking.json");
  const judged = optional("ranking-models.json");
  fetch("results.json")
    .then((response) => {
      if (!response.ok) throw new Error(`results.json: HTTP ${response.status}`);
      return Promise.all([response.json(), people, judged]);
    })
    .then(([data, people, judged]) => {
      makerInfo = data.makers || {};
      for (const [which, found] of [["people", people], ["models", judged]]) {
        rankings[which] = found?.pictures?.length ? found : null;
        for (const entry of rankings[which]?.pictures || []) placesBy[which].set(entry.image, entry);
      }
      models = data.models.map((model) => ({ ...model, summary: summarise(model) }));
      useRanking(rankings.people ? "people" : "models");
      render();
      renderBest();
      showHash();
    })
    .catch((error) => {
      document.getElementById("models").replaceChildren(el("p", { class: "loading" }, `Could not load results: ${error.message}`));
    });
}

setup();
