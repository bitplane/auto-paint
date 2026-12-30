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

// Which of the model's runs at this effort it is, from 1: anyone can add runs, so there may be several.
function runNumber(model, run) {
  const same = sortedRuns(model).filter((other) => other.effort === run.effort);
  return same.indexOf(run) + 1;
}

// The part of a run's link after the model id: its effort, or "run" for a model with no effort settings.
// Further runs at the same effort use their picture's name, which never changes.
function runKey(model, run) {
  return runNumber(model, run) === 1 ? run.effort || "run" : run.image.split("/").pop().replace(/\.png$/, "");
}

// "High", or "High 2" for the second run at high effort.
function runName(model, run) {
  const number = runNumber(model, run);
  return effortName(run.effort) + (number > 1 ? ` ${number}` : "");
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
    video ? el("a", { class: "watch-link", href: video, target: "_blank", rel: "noopener" }, "▶ Watch it paint") : null);
}

// The maker's logo, or nothing for a maker without one. The name always sits beside it, so it's decoration.
function logo(maker, size) {
  const src = makerInfo[maker]?.logo;
  return src ? el("img", { class: "logo", src, alt: "", width: size, height: size }) : null;
}

function sum(runs, key) {
  return runs.some((run) => run[key] === undefined) ? undefined : runs.reduce((total, run) => total + run[key], 0);
}

// The average over a model's efforts of each effort's average, so an effort with extra runs counts once.
function effortMean(runs, key) {
  if (!runs.length || runs.some((run) => run[key] === undefined)) return undefined;
  const efforts = Map.groupBy(runs, (run) => run.effort);
  return [...efforts.values()].reduce((total, group) => total + sum(group, key) / group.length, 0) / efforts.size;
}

function placeCell(best) {
  if (!best) return el("td", { class: "num" }, "—");
  const range = best.low === best.high ? "" : `, could be ${ordinal(best.low)}–${ordinal(best.high)}`;
  return el("td", { class: "num", title: `${effortName(best.effort)} effort${range}` }, ordinal(best.place));
}

function summarise(model) {
  return {
    score: effortMean(model.runs.filter((run) => run.score !== undefined), "score"),
    time: sum(model.runs, "elapsed_seconds"),
    cost: sum(model.runs, "cost_usd"),
    timeEach: effortMean(model.runs, "elapsed_seconds"),
    costEach: effortMean(model.runs, "cost_usd"),
  };
}

// Effort order; runs at the same effort stay in results.json's order, which is when they were drawn.
function sortedRuns(model) {
  const rank = (run) => (EFFORTS.includes(run.effort) ? EFFORTS.indexOf(run.effort) : EFFORTS.length);
  return [...model.runs].sort((a, b) => rank(a) - rank(b));
}

// A model's runs as rows: the first run at each of its efforts, then the second, and so on, so each
// effort keeps its own column. An effort with fewer runs leaves a gap (null) in the later rows.
function runRows(model) {
  const efforts = [...Map.groupBy(sortedRuns(model), (run) => run.effort).values()];
  const depth = Math.max(...efforts.map((runs) => runs.length));
  return Array.from({ length: depth }, (_, row) => efforts.map((runs) => runs[row] || null));
}

const ROWS_SHOWN = 3;  // A model window shows this many rows of runs, and a button for the rest.

let models = [];
let makerInfo = {};  // Maker name to {logo}, from results.json.
let sortKey = "default";
let ascending = false;
const opened = new Set();  // Maker sections start closed, so the page doesn't load every picture at once.
let pageRuns = [];  // Every [model, run] pair in the order the page shows them, for arrow-key browsing.
let browse = null;  // The list the open picture was opened from: pageRuns, or the best pictures in order.
let current = null;
// People's ranking (ranking.json) and the AI judges' (ranking-models.json), kept apart: either may be missing.
const rankings = { people: null, models: null };
const placesBy = { people: new Map(), models: new Map() };  // Picture path to its {place, low, high}, per ranking.
let rankedBy = "models";  // Which ranking the best pictures and the Best place column follow.
let ranking = null;  // rankings[rankedBy].
let ranked = new Map();  // placesBy[rankedBy].
let showAllBest = false;
let bestGroup = "model";  // What one tile in Best pictures stands for: a maker, a model, a model at one effort, or a picture.
let groupList = [];  // The grouped entries Best pictures shows, for the popup's arrow keys.
let groupIndex = 0;
// A mismatch's closing line is the reviewer's description, read out in place of the joke.
const MISMATCH = "Not what it meant to draw: that's what the reviewer saw instead.";
const BEST_SHOWN = 20;  // Four rows of five at full width.

const SORTS = {
  name: (model) => model.name.toLowerCase(),
  maker: (model) => `${model.maker} ${model.name}`.toLowerCase(),
  score: (model) => model.summary.score ?? -1,
  place: (model) => model.summary.place?.place ?? Infinity,
  time: (model) => model.summary.timeEach ?? Infinity,
  cost: (model) => model.summary.costEach ?? Infinity,
  released: (model) => model.released ?? "",
  date: (model) => model.date,
};

function compare(x, y) {
  return x < y ? -1 : x > y ? 1 : 0;
}

// The version number in a model's name, such as [6, 3] for "GPT-6.3 Astra". A size such as the
// "30B" in "Muse Glimmer 30B" is not a version.
function version(model) {
  return (model.name.match(/\d+(?:\.\d+)*(?![\d.]|[Bb]\b)/) || ["0"])[0].split(".").map(Number);
}

function newerFirst(a, b) {
  const x = version(a), y = version(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if ((x[i] ?? 0) !== (y[i] ?? 0)) return (y[i] ?? 0) - (x[i] ?? 0);
  }
  return 0;
}

// Default order: makers by their most recent test, then each maker's flagship line first, newest version first,
// and a model's later releases under one version number (such as dated updates) newest first.
function defaultOrder(list) {
  const latest = new Map();
  for (const model of list) {
    if (!latest.has(model.maker) || model.date > latest.get(model.maker)) latest.set(model.maker, model.date);
  }
  return [...list].sort((a, b) =>
    compare(latest.get(b.maker), latest.get(a.maker)) || compare(a.maker, b.maker) ||
    (a.tier ?? 99) - (b.tier ?? 99) || newerFirst(a, b) || compare(b.released ?? "", a.released ?? "") ||
    compare(a.name, b.name));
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
    el("td", {}, el("a", { href: `#${model.id}` }, model.name)),
    el("td", { class: "maker" }, logo(model.maker, 16), model.maker),
    ranking ? placeCell(model.summary.place) : null,
    el("td", { class: "num" }, model.summary.score === undefined ? "—" : model.summary.score.toFixed(1)),
    el("td", { class: "num" }, duration(model.summary.timeEach)),
    el("td", { class: "num" }, money(model.summary.costEach)),
    el("td", { class: "num" }, day(model.released)),
    el("td", { class: "num" }, month(model.date)),
  )));

  // Group by maker. Each maker sits where its first model falls in the current sort.
  const makers = new Map();
  for (const model of order) {
    if (!makers.has(model.maker)) makers.set(model.maker, []);
    makers.get(model.maker).push(model);
  }
  pageRuns = [...makers.values()].flat().flatMap((model) => runRows(model).flat().filter(Boolean).map((run) => [model, run]));
  document.getElementById("models").replaceChildren(...[...makers].map(([maker, group]) => {
    const section = el("details", { class: "provider", open: opened.has(maker), "data-maker": maker },
      el("summary", {},
        logo(maker, 24),
        el("span", { class: "provider-name" }, maker),
        el("span", { class: "provider-meta" },
          `${group.length} ${group.length === 1 ? "model" : "models"}`)),
      group.map(modelWindow));
    section.addEventListener("toggle", () => {
      if (section.open) opened.add(maker);
      else opened.delete(maker);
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

// A model's place among the models by its best effort, an effort scored by the average of its pictures.
// From rank.py, as {place, low, high, effort, of}.
function modelPlace(model, which) {
  const list = rankings[which]?.models || [];
  const entry = list.find((candidate) => candidate.id === model.id);
  return entry && { place: entry.place, low: entry.low, high: entry.high, effort: entry.effort, of: list.length };
}

// Point the page at one ranking, and give each model its best effort's place in it.
function useRanking(which) {
  rankedBy = rankings[which] ? which : which === "models" ? "people" : "models";
  ranking = rankings[rankedBy];
  ranked = placesBy[rankedBy];
  for (const model of models) {
    const best = modelPlace(model, rankedBy);
    if (best) model.summary.place = best;
    else delete model.summary.place;
  }
  for (const button of document.querySelectorAll("#best-by button")) {
    button.setAttribute("aria-pressed", String(button.dataset.by === rankedBy));
    button.hidden = !rankings[button.dataset.by];
  }
  document.getElementById("best-by").hidden = !(rankings.people && rankings.models);
  document.getElementById("place-head").querySelector("button").title = rankedBy === "people"
    ? "Place among the models in the people's ranking, by the model's best effort: the average of its pictures at that effort"
    : "Place among the models in the AI judges' ranking, by the model's best effort: the average of its pictures at that effort";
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
  document.getElementById("best-how").textContent = GROUP_HOW[bestGroup];
  for (const button of document.querySelectorAll("#best-group button")) {
    button.setAttribute("aria-pressed", String(button.dataset.group === bestGroup));
  }
  const entries = bestGroup === "picture" ? null : groupEntries(bestGroup);
  const total = entries ? entries.length : best.length;
  const tiles = entries
    ? entries.map((entry, index) => groupTile(entry, () => openGroup(entries, index)))
    : best.map(([model, run, entry]) => bestTile(model, run, entry, best));
  document.getElementById("best-runs").replaceChildren(...(showAllBest ? tiles : tiles.slice(0, BEST_SHOWN)));
  const more = document.getElementById("best-all");
  more.hidden = total <= BEST_SHOWN;
  more.textContent = showAllBest ? `Show the top ${BEST_SHOWN}` : `Show all ${total}`;
}

const GROUP_HOW = {
  maker: "Each maker is placed by its best model at its best effort.",
  model: "Each model is placed by its best effort, an effort scoring the average of its pictures, so more runs make a place surer, not better.",
  effort: "Each model at each effort is placed by the average of its pictures.",
  picture: "",
};

// Best pictures grouped: each entry is {place: {place, low, high}, model, run (the picture on its tile), title,
// name, note, children()}, best first. children() gives the top of the level below, for the popup.
function groupEntries(level, within) {
  const byId = new Map(models.map((model) => [model.id, model]));
  const placeOf = (run) => ranked.get(run.image)?.place ?? Infinity;
  const bestOf = (runs) => [...runs].sort((a, b) => placeOf(a) - placeOf(b))[0];
  const rankedAt = (model, effort) => model.runs.filter((run) => (run.effort ?? null) === effort && ranked.has(run.image));

  if (level === "maker") {
    return (ranking.makers || []).flatMap((entry) => {
      const top = groupEntries("model", entry.maker)[0];
      return top ? [{ place: entry, model: top.model, run: top.run, title: entry.maker, name: entry.maker, maker: entry.maker,
        note: `${entry.models} ${entry.models === 1 ? "model" : "models"}`,
        children: () => groupEntries("model", entry.maker).slice(0, 3) }] : [];
    });
  }
  if (level === "model") {
    return (ranking.models || []).filter((entry) => !within || byId.get(entry.id)?.maker === within)
      .sort((a, b) => a.place - b.place).flatMap((entry) => {
        const model = byId.get(entry.id);
        const runs = model ? rankedAt(model, entry.effort) : [];
        return runs.length ? [{ place: { place: entry.place, low: entry.low, high: entry.high }, model, run: bestOf(runs),
          title: model.name, name: model.name,
          note: entry.effort ? `Best at ${effortName(entry.effort).toLowerCase()} effort` : "",
          children: () => groupEntries("effort", model.id).slice(0, 3) }] : [];
      });
  }
  // A model at one effort: within a model's popup it's named for its effort alone.
  return (ranking.efforts || []).filter((entry) => !within || entry.id === within).flatMap((entry) => {
    const model = byId.get(entry.id);
    const runs = model ? rankedAt(model, entry.effort) : [];
    if (!runs.length) return [];
    const effort = entry.effort ? `${effortName(entry.effort).toLowerCase()} effort` : null;
    return [{ place: entry, model, run: bestOf(runs), title: [model.name, effort].filter(Boolean).join(", "),
      name: within ? effortName(entry.effort) : [model.name, effort && effortName(entry.effort).toLowerCase()].filter(Boolean).join(", "),
      note: `${entry.pictures} ${entry.pictures === 1 ? "picture" : "pictures"}`,
      children: () => runs.sort((a, b) => placeOf(a) - placeOf(b)).slice(0, 3).map((run) => ({
        place: ranked.get(run.image), model, run, name: runName(model, run), note: run.subject || "" })) }];
  });
}

function groupTile(entry, open) {
  const button = el("button", { class: "tile", type: "button" },
    el("span", { class: "frame" },
      el("img", { src: entry.run.image, alt: entry.run.subject || "", width: 720, height: 480, loading: "lazy" })),
    el("span", { class: "caption" },
      el("span", { class: "place" }, ordinal(entry.place.place)),
      el("span", { class: "range", title: "Where it could really be" }, placeRange(entry.place))),
    el("span", { class: "model-name" }, entry.name),
    el("span", { class: "subject" }, entry.note));
  button.addEventListener("click", open);
  return el("div", { class: "cell" }, button);
}

// A grouped entry's popup: its place, a link to all of it, and the top three of the level below.
function openGroup(entries, index) {
  groupList = entries;
  groupIndex = index;
  const entry = entries[index];
  const dialog = document.getElementById("group");
  const of = entries.length;
  document.getElementById("group-title").textContent = entry.title;
  const link = entry.maker
    ? el("a", { href: "#models" }, `${entry.maker}'s models`)
    : el("a", { href: `#${entry.model.id}` }, `All of ${entry.model.name}'s pictures`);
  if (entry.maker) {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      dialog.close();
      showMaker(entry.maker);
    });
  } else {
    link.addEventListener("click", () => dialog.close());
  }
  const children = entry.children();
  const pictures = children.map((child) => [child.model, child.run]);
  dialog.querySelector(".group-body").replaceChildren(
    el("p", { class: "group-place" }, `${ordinal(entry.place.place)} of ${of}`,
      entry.place.low === entry.place.high ? "" : `, could be ${placeRange(entry.place)}`, ". ", entry.note ? `${entry.note}. ` : "", link),
    el("div", { class: "runs group-top" }, children.map((child) => groupTile(child, () => {
      dialog.close();
      if (entry.maker) {
        history.replaceState(null, "", `#${child.model.id}`);
        showHash();
        return;
      }
      browse = pictures;
      history.replaceState(null, "", `#${child.model.id}/${runKey(child.model, child.run)}`);
      openRun(child.model, child.run);
    }))));
  if (!dialog.open) dialog.showModal();
}

// The Models tab, scrolled to one maker's section, opened.
function showMaker(maker) {
  history.replaceState(null, "", "#models");
  showTab("models");
  const section = [...document.querySelectorAll("details.provider")].find((node) => node.dataset.maker === maker);
  if (!section) return;
  section.open = true;
  section.scrollIntoView();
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
    el("span", { class: "model-name" }, run.effort || runNumber(model, run) > 1
      ? `${model.name}, ${runName(model, run).toLowerCase()}` : model.name),
    el("span", { class: "subject" }, run.subject || ""));
  button.addEventListener("click", () => {
    browse = best.map(([bestModel, bestRun]) => [bestModel, bestRun]);
    history.replaceState(null, "", `#${model.id}/${runKey(model, run)}`);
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
      runGrid(model)));
}

// Each row starts in the first column, so the efforts line up down the window.
function runGrid(model) {
  const rows = runRows(model);
  const grid = el("div", { class: "runs" }, rows.flatMap((row, number) => row.map((run, column) => {
    const cell = run ? tile(model, run) : el("div", { class: "gap" });
    if (column === 0) cell.classList.add("row-start");
    if (number >= ROWS_SHOWN) cell.classList.add("extra");
    return cell;
  })));
  const hidden = rows.slice(ROWS_SHOWN).flat().filter(Boolean).length;
  if (!hidden) return grid;
  const button = el("button", { type: "button" }, `More (${hidden})`);
  button.addEventListener("click", () => {
    const open = grid.classList.toggle("expanded");
    button.textContent = open ? "Fewer" : `More (${hidden})`;
  });
  return [grid, el("p", { class: "runs-more" }, button)];
}

function tile(model, run) {
  const button = el("button", { class: "tile", type: "button" },
    el("span", { class: "frame" },
      el("img", { src: run.image, alt: run.subject || "", width: 720, height: 480, loading: "lazy" })),
    el("span", { class: "caption" },
      el("span", { class: "effort" }, runName(model, run)),
      el("span", { class: "score", title: "The model's rating of its own picture" },
        run.score === undefined ? "" : `rates it ${run.score}/10`)),
    el("span", { class: "subject" }, run.subject || ""),
    run.comment ? el("span", { class: "comment", title: run.mismatch ? MISMATCH : null }, `“${run.comment}”`) : null,
    el("span", { class: "stats" }, `${duration(run.elapsed_seconds)} · ${money(run.cost_usd)}`));
  button.addEventListener("click", () => {
    browse = pageRuns;
    history.replaceState(null, "", `#${model.id}/${runKey(model, run)}`);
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
  history.replaceState(null, "", `#${next[0].id}/${runKey(...next)}`);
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

  const number = runNumber(model, run);
  document.getElementById("run-title").textContent = [model.name, run.effort ? `${effortName(run.effort).toLowerCase()} effort` : null,
    number > 1 ? `run ${number}` : null].filter(Boolean).join(", ");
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
      el("dt", {}, "Paintrs"), el("dd", {}, run.paintrs_version),
      el("dt", {}, "Command"), el("dd", {}, el("code", {}, run.command))),
    video ? el("p", { class: "watch" }, el("a", { href: video, target: "_blank", rel: "noopener" }, "▶ Watch it paint")) : null,
  ].filter(Boolean));
  if (!dialog.open) dialog.showModal();
  preloadNeighbours();
  dialog.scrollTop = 0;
}

// The page's tabs. Each has its own address; a model's or a picture's address opens Models.
const TABS = ["ranking", "models", "charts", "dropped"];
let currentTab = "ranking";

function showTab(tab) {
  currentTab = tab;
  if (tab === "dropped") loadDropped();
  if (tab === "charts" && models.length && !chart.drawn) {
    chart.drawn = true;
    renderChartMakers();
    renderChart();
  }
  for (const part of document.querySelectorAll("[data-tab]")) {
    if (part.getAttribute("role") === "tab") {
      part.setAttribute("aria-selected", String(part.dataset.tab === tab));
    } else {
      part.hidden = part.dataset.tab !== tab;
    }
  }
}

// The Charts tab: one point per model, x chosen from a few measures, y its place in a ranking.
const SVG = "http://www.w3.org/2000/svg";
const CHART = { width: 1000, height: 560, left: 64, right: 24, top: 18, bottom: 52 };
// The AI judges' ranking by default: they have seen every picture, and people only some.
const chart = { x: "released", by: "models", hidden: new Set(), drawn: false };

const X_AXES = {
  released: {
    label: "Released",
    value: (model) => (model.released ? Date.parse(model.released + "T00:00:00Z") : undefined),
    show: (value) => day(new Date(value).toISOString().slice(0, 10)),
  },
  cost: {
    label: "Cost per picture (log scale)",
    log: true,
    value: (model) => model.summary.costEach,
    show: (value) => money(value),
  },
  score: {
    label: "Average self-rating",
    value: (model) => model.summary.score,
    show: (value) => `${value.toFixed(1)}/10`,
  },
};

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, value] of Object.entries(attributes)) if (value !== undefined) node.setAttribute(key, value);
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

// Where each model sits among the models in the chosen ranking, by its best effort.
function chartPlace(model) {
  return modelPlace(model, chart.by);
}

function niceTicks(low, high, count) {
  const step = 10 ** Math.floor(Math.log10((high - low) / count));
  const size = [1, 2, 5, 10].map((m) => m * step).find((s) => (high - low) / s <= count) || step * 10;
  const ticks = [];
  for (let tick = Math.ceil(low / size) * size; tick <= high + 1e-9; tick += size) ticks.push(tick);
  return ticks;
}

function renderChart() {
  const axis = X_AXES[chart.x];
  const shown = models.filter((model) => !chart.hidden.has(model.maker));
  const points = shown.map((model) => ({ model, x: axis.value(model), place: chartPlace(model) }))
    .filter((point) => point.x !== undefined && point.place);
  const missing = shown.length - points.length;
  const of = points[0]?.place.of || 1;
  const { width, height, left, right, top, bottom } = CHART;

  const xs = points.map((point) => (axis.log ? Math.log10(point.x) : point.x));
  let [xLow, xHigh] = xs.length ? [Math.min(...xs), Math.max(...xs)] : [0, 1];
  if (chart.x === "score") [xLow, xHigh] = [Math.min(xLow, 4), 10];
  const pad = (xHigh - xLow || 1) * 0.04;
  xLow -= pad;
  xHigh += pad;
  const sx = (value) => left + ((axis.log ? Math.log10(value) : value) - xLow) / (xHigh - xLow) * (width - left - right);
  // Half a place of room past the last, so the bottom points clear the axis labels.
  const sy = (place) => top + (place - 1) / Math.max(of - 0.5, 1) * (height - top - bottom);

  const grid = svg("g", { class: "grid" });
  for (const place of [1, ...niceTicks(0, of, 8).filter((tick) => tick >= 5)]) {
    grid.append(svg("line", { x1: left, x2: width - right, y1: sy(place), y2: sy(place) }),
      svg("text", { x: left - 8, y: sy(place) + 4, class: "tick y" }, ordinal(place)));
  }
  let xticks;
  if (chart.x === "released") {
    xticks = [];
    const date = new Date(xLow);
    for (let d = Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 1); d <= xHigh; ) {
      xticks.push([d, new Date(d).toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" })]);
      const next = new Date(d);
      d = Date.UTC(next.getUTCFullYear(), next.getUTCMonth() + 1, 1);
    }
    if (xticks.length > 10) xticks = xticks.filter((_, i) => i % 2 === 0);
  } else if (axis.log) {
    xticks = [];
    for (let power = Math.ceil(xLow); power <= xHigh; power++) xticks.push([10 ** power, money(10 ** power).replace(/\.?0+$/, "")]);
  } else {
    xticks = niceTicks(xLow, xHigh, 8).map((tick) => [tick, String(tick)]);
  }
  for (const [value, text] of xticks) {
    grid.append(svg("line", { x1: sx(value), x2: sx(value), y1: top, y2: height - bottom }),
      svg("text", { x: sx(value), y: height - bottom + 20, class: "tick x" }, text));
  }
  grid.append(svg("text", { x: (left + width - right) / 2, y: height - 8, class: "axis-label" }, axis.label),
    svg("text", { x: 14, y: (top + height - bottom) / 2, class: "axis-label",
      transform: `rotate(-90 14 ${(top + height - bottom) / 2})` },
    "Place among models, by best effort"));

  // Release order within a family: is each release better than the last?
  const lines = svg("g", { class: "families" });
  if (chart.x === "released") {
    const families = new Map();
    for (const point of points) if (point.model.family) {
      families.set(point.model.family, [...(families.get(point.model.family) || []), point]);
    }
    for (const [family, members] of families) {
      if (members.length < 2) continue;
      members.sort((a, b) => a.x - b.x);
      lines.append(svg("polyline", { "data-family": family,
        points: members.map((point) => `${sx(point.x)},${sy(point.place.place)}`).join(" ") }));
    }
  }
  // Best value: the models no other model beats on both price and place.
  const frontier = new Set();
  if (chart.x === "cost") {
    let best = Infinity;
    const path = [];
    for (const point of [...points].sort((a, b) => a.x - b.x || a.place.place - b.place.place)) {
      if (point.place.place >= best) continue;
      if (path.length) path.push(`H${sx(point.x)}`);
      path.push(`${path.length ? "V" : "M"}${path.length ? sy(point.place.place) : `${sx(point.x)},${sy(point.place.place)}`}`);
      best = point.place.place;
      frontier.add(point);
    }
    lines.append(svg("path", { class: "frontier", d: path.join(" ") }));
  }

  const marks = svg("g", { class: "marks" });
  for (const point of points) {
    const cx = sx(point.x);
    const cy = sy(point.place.place);
    point.cx = cx;
    point.cy = cy;
    const src = makerInfo[point.model.maker]?.logo;
    marks.append(svg("g", { class: "point", "data-id": point.model.id, "data-family": point.model.family },
      point.place.low !== point.place.high
        ? svg("line", { class: "range", x1: cx, x2: cx, y1: sy(point.place.low), y2: sy(point.place.high) }) : null,
      svg("circle", { cx, cy, r: 11 }),
      src ? svg("image", { href: src, x: cx - 7, y: cy - 7, width: 14, height: 14 }) : null,
      // Left of the point: the line runs off to the right, and nothing cheaper sits above-left of it.
      frontier.has(point) ? svg("text", { x: cx - 15, y: cy - 8, class: "point-label", "text-anchor": "end" }, point.model.name) : null));
  }

  const plot = svg("svg", { viewBox: `0 0 ${width} ${height}`, role: "img",
    "aria-label": `${points.length} models: ${axis.label} against place` }, grid, lines, marks);
  const tip = el("div", { class: "chart-tip", hidden: true });
  const frame = document.getElementById("chart");
  frame.replaceChildren(plot, tip);

  // The nearest model to the pointer, within reach, rather than an exact hit on a small mark.
  let current = null;
  const nearest = (event) => {
    const at = new DOMPoint(event.clientX, event.clientY).matrixTransform(plot.getScreenCTM().inverse());
    let found = null;
    let distance = 30;
    for (const point of points) {
      const d = Math.hypot(point.cx - at.x, point.cy - at.y);
      if (d < distance) [found, distance] = [point, d];
    }
    return found;
  };
  plot.addEventListener("pointermove", (event) => {
    const point = nearest(event);
    if (point === current) return;
    current = point;
    plot.classList.toggle("hovering", Boolean(point));
    for (const node of plot.querySelectorAll(".on")) node.classList.remove("on");
    tip.hidden = !point;
    plot.style.cursor = point ? "pointer" : "";
    if (!point) return;
    plot.querySelector(`.point[data-id="${CSS.escape(point.model.id)}"]`)?.classList.add("on");
    if (point.model.family) {
      for (const node of plot.querySelectorAll(`[data-family="${CSS.escape(point.model.family)}"]`)) node.classList.add("on");
    }
    const effort = point.place.effort;
    const best = point.model.runs.filter((run) => (run.effort ?? null) === effort)
      .map((run) => [run, placesBy[chart.by].get(run.image)])
      .filter(([, entry]) => entry).sort((a, b) => a[1].place - b[1].place)[0];
    const { place, low, high } = point.place;
    tip.replaceChildren(
      best ? el("img", { src: best[0].image, alt: "", width: 180, height: 120 }) : null,
      el("strong", {}, point.model.name),
      el("span", {}, [point.model.maker, point.model.family].filter(Boolean).join(" · ")),
      el("span", {}, `${ordinal(place)} of ${point.place.of}` + (low === high ? "" : ` (${ordinal(low)}–${ordinal(high)})`)
        + (effort ? `, ${effortName(effort).toLowerCase()} effort` : "")),
      el("span", {}, `${axis.label.replace(" (log scale)", "")}: ${axis.show(point.x)}`));
    // In the corner away from the point, so it covers neither the point nor its neighbours.
    tip.classList.toggle("left", point.cx > width / 2);
    tip.classList.toggle("top", point.cy > height / 2);
  });
  plot.addEventListener("pointerleave", () => {
    current = null;
    tip.hidden = true;
    plot.classList.remove("hovering");
    for (const node of plot.querySelectorAll(".on")) node.classList.remove("on");
  });
  plot.addEventListener("click", (event) => {
    const point = nearest(event);
    if (point) location.hash = point.model.id;
  });

  const ranking = rankings[chart.by];
  document.getElementById("chart-note").replaceChildren(
    chart.x === "released" ? "Lines join each family's releases in order. " : "",
    chart.x === "cost" ? "The line marks the models that no cheaper model beats. " : "",
    chart.x === "score" ? "How a model rates its own pictures, against where they rank. " : "",
    "Bars show where a model could really be. ",
    ranking ? `Ranked by ${chart.by === "people" ? `${count(ranking.judges)} ${ranking.judges === 1 ? "person" : "people"}`
      : `${ranking.judges} AI judges`} from ${count(ranking.grids)} grids. ` : "",
    missing ? `${missing} ${missing === 1 ? "model isn't" : "models aren't"} shown: no ${chart.x === "cost" ? "cost" : chart.x === "released" ? "release date" : "rating"} or not ranked yet.` : "");
}

function setupCharts() {
  const group = (id, key) => {
    for (const button of document.querySelectorAll(`#${id} button`)) {
      button.addEventListener("click", () => {
        chart[key] = button.dataset.value;
        for (const other of document.querySelectorAll(`#${id} button`)) {
          other.setAttribute("aria-pressed", String(other === button));
        }
        renderChart();
      });
    }
  };
  group("chart-x", "x");
  group("chart-by", "by");
}

function renderChartMakers() {
  const makers = [...new Set(models.map((model) => model.maker))].sort((a, b) => a.localeCompare(b));
  document.getElementById("chart-makers").replaceChildren(...makers.map((maker) => {
    const button = el("button", { type: "button", "aria-pressed": String(!chart.hidden.has(maker)) }, logo(maker, 16), maker);
    button.addEventListener("click", () => {
      if (chart.hidden.has(maker)) chart.hidden.delete(maker);
      else chart.hidden.add(maker);
      button.setAttribute("aria-pressed", String(!chart.hidden.has(maker)));
      renderChart();
    });
    return button;
  }));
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
  const pane = el("div", { class: "pane", id: `dropped-${model.id}-pane` },
    el("p", { class: "dropped-why" }, logo(model.maker, 20), model.why),
    ...model.runs.map((run) => droppedRun(model, run)));
  // Minimise folds the window down to its title bar, so the next model is a short scroll away.
  const minimise = el("button", { type: "button", class: "close minimise", "aria-expanded": "true",
    "aria-controls": pane.id, "aria-label": `Minimise ${model.name}`, title: "Minimise" }, "_");
  minimise.addEventListener("click", () => {
    const folding = !pane.hidden;
    pane.hidden = folding;
    minimise.textContent = folding ? "□" : "_";
    minimise.title = folding ? "Restore" : "Minimise";
    minimise.setAttribute("aria-label", `${folding ? "Restore" : "Minimise"} ${model.name}`);
    minimise.setAttribute("aria-expanded", String(!folding));
  });
  return el("section", { class: "window model", id: `dropped-${model.id}`, "aria-labelledby": `dropped-${model.id}-title` },
    el("h2", { class: "titlebar" },
      el("span", { id: `dropped-${model.id}-title` }, model.name),
      el("span", { class: "titlebar-end" },
        el("span", { class: "meta" }, `${model.maker} · ${model.via} · dropped ${day(model.dropped)}`),
        minimise)),
    pane);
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
  const [id, key] = decodeURIComponent(location.hash.slice(1)).split("/");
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
  const run = model.runs.find((candidate) => runKey(model, candidate) === key)
    || model.runs.find((candidate) => candidate.image.endsWith(`/${key}.png`));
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
  const group = document.getElementById("group");
  group.querySelector(".close").addEventListener("click", () => group.close());
  group.addEventListener("click", (event) => { if (event.target === group) group.close(); });
  group.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      openGroup(groupList, (groupIndex + (event.key === "ArrowRight" ? 1 : -1) + groupList.length) % groupList.length);
    }
  });
  for (const button of document.querySelectorAll("#best-group button")) {
    button.addEventListener("click", () => {
      bestGroup = button.dataset.group;
      renderBest();
    });
  }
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
  setupCharts();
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
      useRanking("models");
      if (!rankings.models) {
        chart.by = "people";
        for (const button of document.querySelectorAll("#chart-by button")) {
          button.setAttribute("aria-pressed", String(button.dataset.value === "people"));
        }
      }
      render();
      renderBest();
      showHash();
    })
    .catch((error) => {
      document.getElementById("models").replaceChildren(el("p", { class: "loading" }, `Could not load results: ${error.message}`));
    });
}

setup();
