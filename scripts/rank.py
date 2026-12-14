#!/usr/bin/env python3
"""Rank the site's pictures by picking the best from a grid.

`serve` opens a page that shows a grid of pictures. You click the best, it
goes, and you click the best of the rest, until one is left or you say the
rest are bad; then a fresh grid comes. A picture you bin leaves the grid and
is never shown to you again. Each grid is one line in
ranking/answers/<judge>.jsonl, naming the pictures shown, the ones clicked,
best first, and any binned. Those files are the only state: the ranking is fitted from all of
them every time, so another person's answers merge by adding their file, and
new pictures and removed models need nothing.

The fit is Plackett-Luce, which is Bradley-Terry for orderings: each picture
has a score, and the chance of picking a picture as the best of a set is its
share of exp(score) over the set. Each click is one such pick from what was
left, and a binned picture loses to every picture in its grid that wasn't binned. A normal prior on the scores keeps them finite for a picture that has
never lost, and the fit's covariance says how sure each score is.

Each person's grids are chosen from a fit of their own answers alone, so
everyone brings their own opinion rather than being steered towards what
others already decided. The next grid is built from the pairs whose order
that fit is least sure of, so a new picture, whose score is unknown, comes up
first and finds its place quickly. The published ranking fits everyone's
answers together.

Every picture gets a range of places it could be in, from scores drawn from
the fit's uncertainty: "12th, between 8th and 17th". The ranking is as good as
those ranges are narrow.

`show` prints the ranking, `publish` writes it to site/ranking.json for the
results page (the Pages workflow does this on every deploy), and `check`
makes sure every answer file is well formed (CI does this on pull requests).

AI models judge too, through scripts/judge.py. Their answers go in
ranking/judges/<model id>.jsonl, never among people's, and are fitted into a
ranking of their own, site/ranking-models.json, with every model pooled.
`compare` says how far any two judges, people or models, agree.
"""

import argparse
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import random
import re
import sys
import threading
from urllib.parse import parse_qs, urlparse

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
ANSWERS = ROOT / "ranking" / "answers"
JUDGES = ROOT / "ranking" / "judges"  # AI models' answers: ranked apart from people's
PAGE = ROOT / "ranking" / "compare.html"
PUBLISHED = SITE / "ranking.json"
PUBLISHED_MODELS = SITE / "ranking-models.json"

PRIOR_SD = 2.0
# The percentiles that bound a picture's range of places.
RANGE = (5, 95)
JUDGE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,47}$")  # an AI judge is named for its model and version, dots and all
IMAGE = re.compile(r"^images/[a-z0-9.-]+/[a-z0-9][a-z0-9.-]*\.png$")


def pictures():
    """Every picture on the site, keyed by its image path."""
    found = {}
    results = SITE / "results.json"
    if not results.is_file():
        sys.exit("No site/results.json: run python scripts/site.py build first")
    for model in json.loads(results.read_text(encoding="utf-8"))["models"]:
        for run in model["runs"]:
            found[run["image"]] = {"image": run["image"], "subject": run["subject"],
                                   "model": model["name"], "maker": model["maker"], "effort": run.get("effort")}
    return found


def answer_file(judge):
    if not JUDGE.match(judge):
        raise ValueError("a judge's name is lower-case letters, digits, dots and dashes")
    return ANSWERS / f"{judge}.jsonl"


def read_answers(folder=ANSWERS):
    """Everyone's answers in folder, as {judge: [answer, ...]}."""
    found = {}
    for file in sorted(folder.glob("*.jsonl")) if folder.exists() else []:
        found[file.stem] = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
    return found


def choices(keys, answers):
    """Each click, grouped by how many pictures were left to pick from.

    Returns {size: (picked, left)}, where picked[c] is the index of the
    picture clicked and left[c] the indexes of the pictures it was picked
    from, for pictures still in keys.
    """
    index = {key: i for i, key in enumerate(keys)}
    groups = {}

    def add(chosen, among):
        groups.setdefault(len(among), ([], []))
        groups[len(among)][0].append(chosen)
        groups[len(among)][1].append(list(among))

    for answer in answers:
        left = [index[key] for key in answer["shown"] if key in index]
        for key in answer["picked"]:
            if key not in index:
                continue
            if len(left) > 1:
                add(index[key], left)
            left.remove(index[key])
        # The rest, unordered among themselves, each beat every binned picture.
        binned = [index[key] for key in answer.get("binned", []) if key in index]
        for rest in left:
            for bad in binned:
                if rest not in binned:
                    add(rest, [rest, bad])
    return {size: (np.array(picked), np.array(left)) for size, (picked, left) in groups.items()}


def fit(keys, answers, start=None):
    """Scores and their covariance, from the answers about pictures in keys."""
    groups = choices(keys, answers)
    n = len(keys)
    scores = np.zeros(n) if start is None else start.copy()
    for _ in range(100):
        hessian = np.eye(n) / PRIOR_SD**2
        gradient = -scores / PRIOR_SD**2
        for picked, left in groups.values():
            weights = np.exp(scores[left] - scores[left].max(axis=1, keepdims=True))
            share = weights / weights.sum(axis=1, keepdims=True)
            np.add.at(gradient, picked, 1)
            np.add.at(gradient, left, -share)
            np.add.at(hessian, (left, left), share)
            np.add.at(hessian, (left[:, :, None], left[:, None, :]), -share[:, :, None] * share[:, None, :])
        step = np.linalg.solve(hessian, gradient)
        scores += step
        if np.abs(step).max() < 1e-6:
            break
    return scores, np.linalg.inv(hessian)


def chance_first_is_better(difference, variance):
    """The chance the first of a pair is better, allowing for uncertainty in the scores."""
    return 1 / (1 + np.exp(-difference / np.sqrt(1 + math.pi * variance / 8)))


def state(keys, answers, size=9, start=None, draws=400):
    """The ranking so far, each picture's range of places, and the most useful grid to show next."""
    n = len(keys)
    scores, covariance = fit(keys, answers, start)
    order = list(np.argsort(-scores))

    variance = np.diag(covariance)
    pair_variance = variance[:, None] + variance[None, :] - 2 * covariance
    p = chance_first_is_better(scores[:, None] - scores[None, :], pair_variance)
    gain = 0.5 * np.log1p(p * (1 - p) * pair_variance)
    np.fill_diagonal(gain, 0)

    # Start from the pair we'd learn most from, then add whichever picture has
    # most to tell us against those already chosen.
    i, j = np.unravel_index(np.argmax(gain), gain.shape)
    grid = [int(i), int(j)]
    while len(grid) < min(size, n):
        worth = gain[:, grid].sum(axis=1)
        worth[grid] = -1
        grid.append(int(np.argmax(worth)))

    # Places from scores drawn from the fit's uncertainty, counted from 1.
    drawn = np.random.default_rng(0).multivariate_normal(scores, covariance, draws, method="cholesky")
    places = np.argsort(np.argsort(-drawn, axis=1), axis=1) + 1
    low, high = np.percentile(places, RANGE, axis=0)
    return {
        "scores": scores,
        "order": order,
        "next": [keys[k] for k in grid],
        "low": low.round().astype(int),
        "high": high.round().astype(int),
        "typical_range": float(np.median(high - low)),
        "drawn": drawn,
    }


def show(options):
    found = pictures()
    keys = sorted(found)
    answers = read_answers(JUDGES if options.models else ANSWERS)
    every = [answer for judge_answers in answers.values() for answer in judge_answers]
    result = state(keys, every)
    seen = {key for answer in every for key in answer["shown"]}
    for place, i in enumerate(result["order"], 1):
        picture = found[keys[i]]
        span = f"{result['low'][i]}-{result['high'][i]}"
        flag = "" if keys[i] in seen else "  (not shown yet)"
        print(f"{place:3}  {span:>7}  {picture['model']}, {picture['effort'] or 'run'}: {picture['subject']}{flag}")
    counts = ", ".join(f"{judge} {len(judge_answers)}" for judge, judge_answers in answers.items()) or "none"
    print(f"\nGrids answered: {counts}. Typical range: {result['typical_range']:.0f} places.")


def publish(options):
    """Write people's ranking to site/ranking.json and the AI judges' to site/ranking-models.json."""
    found = pictures()
    publish_one(found, ANSWERS, PUBLISHED, "person", "people")
    publish_one(found, JUDGES, PUBLISHED_MODELS, "AI judge", "AI judges")


def by_model_and_effort(keys, found):
    """Each model's pictures' positions in keys, grouped by effort. A model is the folder its pictures are in."""
    grouped = {}
    for i, key in enumerate(keys):
        grouped.setdefault(key.split("/")[1], {}).setdefault(found[key]["effort"], []).append(i)
    return grouped


def effort_means(values, efforts):
    """Each effort's average along the last axis of values, stacked on a new last axis in efforts' order."""
    return np.stack([values[..., positions].mean(axis=-1) for positions in efforts.values()], axis=-1)


def effort_mean(values, efforts):
    """The average over a model's efforts of each effort's average, along the last axis of values.

    Each effort counts once however many runs it has, so extra runs make a model's
    place surer without tilting it towards the efforts that got them.
    """
    return effort_means(values, efforts).mean(axis=-1)


def places_of(scores):
    """Place (1 is best) of each column in every row of draws, then each column's median place and range."""
    places = np.argsort(np.argsort(-scores, axis=1), axis=1) + 1
    low, high = np.percentile(places, RANGE, axis=0).round().astype(int)
    return np.median(places, axis=0), low, high


def ranked(scores, entries):
    """entries, one per column of scores (draws by columns), best first, each given its place and range."""
    _, low, high = places_of(scores)
    order = np.argsort(-scores.mean(axis=0))
    return [{**entries[i], "place": place, "low": int(low[i]), "high": int(high[i])} for place, i in enumerate(order, 1)]


def group_places(keys, drawn, found):
    """Each model at each effort, by the average of its pictures, and each maker, by its best model's best
    effort: the groups the ranking page can show in place of single pictures."""
    by_model = by_model_and_effort(keys, found)
    names = sorted(by_model)
    columns, entries = [], []
    for name in names:
        means = effort_means(drawn, by_model[name])
        for column, (effort, positions) in enumerate(by_model[name].items()):
            columns.append(means[:, column])
            entries.append({"id": name, "effort": effort, "pictures": len(positions)})
    efforts = ranked(np.stack(columns, axis=1), entries)

    maker_of = {key.split("/")[1]: found[key]["maker"] for key in keys}
    makers = sorted(set(maker_of.values()))
    bests = {name: effort_means(drawn, by_model[name]).max(axis=-1) for name in names}
    scores = np.stack([np.max([bests[name] for name in names if maker_of[name] == maker], axis=0) for maker in makers], axis=1)
    makers = ranked(scores, [{"maker": maker, "models": sum(maker_of[name] == maker for name in names)} for maker in makers])
    return efforts, makers


def model_places(keys, drawn, found):
    """Each model's place among the models two ways: by the average score of its ranked pictures,
    effort by effort, and by its best effort, an effort's score being the average of its pictures.

    Neither gives a model with more runs more chances: extra runs only make an
    effort's average surer. Working within each draw of the scores carries the
    pictures' uncertainty through to the models' ranges.
    """
    by_model = by_model_and_effort(keys, found)
    names = sorted(by_model)
    per_effort = [effort_means(drawn, by_model[name]) for name in names]  # each (draws, efforts)
    means = np.stack([efforts.mean(axis=-1) for efforts in per_effort], axis=1)
    bests = np.stack([efforts.max(axis=-1) for efforts in per_effort], axis=1)
    _, low, high = places_of(means)
    _, best_low, best_high = places_of(bests)
    best_place = {i: place for place, i in enumerate(np.argsort(-bests.mean(axis=0)), 1)}
    best_effort = [list(by_model[name])[int(np.argmax(efforts.mean(axis=0)))] for name, efforts in zip(names, per_effort)]
    order = np.argsort(-means.mean(axis=0))
    return [{"id": names[i], "place": place, "low": int(low[i]), "high": int(high[i]),
             "best": best_place[i], "best_low": int(best_low[i]), "best_high": int(best_high[i]),
             "best_effort": best_effort[i],
             "pictures": sum(len(positions) for positions in by_model[names[i]].values())}
            for place, i in enumerate(order, 1)]


def publish_one(found, folder, path, one, many):
    """The ranking of every picture the judges in folder have been shown."""
    answers = {judge: found_answers for judge, found_answers in read_answers(folder).items() if found_answers}
    every = [answer for judge_answers in answers.values() for answer in judge_answers]
    shown = sorted({key for answer in every for key in answer["shown"] if key in found})
    ranked = []
    if len(shown) >= 2:
        result = state(shown, every, draws=2000)
        ranked = [{"image": shown[i], "place": place, "low": int(result["low"][i]), "high": int(result["high"][i])}
                  for place, i in enumerate(result["order"], 1)]
        models = model_places(shown, result["drawn"], found)
        efforts, makers = group_places(shown, result["drawn"], found)
    published = {
        "judges": len(answers),
        **({"names": sorted(answers)} if folder == JUDGES else {}),  # models are named; people aren't
        "grids": len(every),
        "clicks": sum(len(answer["picked"]) for answer in every),
        "pictures": ranked,
        "models": models if len(shown) >= 2 else [],
        "efforts": efforts if len(shown) >= 2 else [],
        "makers": makers if len(shown) >= 2 else [],
    }
    path.write_text(json.dumps(published, indent=1) + "\n", encoding="utf-8")
    print(f"Ranked {len(ranked)} of {len(found)} pictures from {len(every)} grids by {len(answers)} "
          f"{one if len(answers) == 1 else many}; wrote {path.relative_to(ROOT)}")


def judge_answers(name):
    """One judge's answers, a person's or a model's."""
    for folder in (ANSWERS, JUDGES):
        file = folder / f"{name}.jsonl"
        if file.is_file():
            return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
    known = sorted(file.stem for folder in (ANSWERS, JUDGES) if folder.exists() for file in folder.glob("*.jsonl"))
    raise SystemExit(f"No judge {name!r}; known: {', '.join(known)}")


def tiers(answer):
    """Each picture's tier in an answer: picks 0, 1, 2…, then the rest tied, then the binned tied last."""
    tier = {key: i for i, key in enumerate(answer["picked"])}
    binned = set(answer.get("binned", []))
    for key in answer["shown"]:
        tier.setdefault(key, len(answer["picked"]) + (key in binned))
    return tier


def rank_correlation(x, y):
    """Spearman's: 1 when two lists of scores put things in the same order, 0 when unrelated."""
    return float(np.corrcoef(np.argsort(np.argsort(x)), np.argsort(np.argsort(y)))[0, 1])


def compare(options):
    """How far the second judge agrees with the first, on the grids they both answered and over the whole ranking."""
    found = pictures()
    first, second = judge_answers(options.first), judge_answers(options.second)
    grids = {tuple(sorted(answer["shown"])): answer for answer in first}
    both = [(grids[key], answer) for answer in second if (key := tuple(sorted(answer["shown"]))) in grids]
    print(f"{options.first}: {len(first)} grids, {options.second}: {len(second)} grids, {len(both)} grids in both")
    if both:
        same = ordered = top = top3 = 0
        lean = {}  # maker: [times second put it higher than first did, lower]
        for a, b in both:
            ta, tb = tiers(a), tiers(b)
            for x, y in ((x, y) for i, x in enumerate(a["shown"]) for y in a["shown"][i + 1:]):
                if ta[x] == ta[y] or tb[x] == tb[y]:
                    continue
                ordered += 1
                same += (ta[x] < ta[y]) == (tb[x] < tb[y])
                makers = {found[key]["maker"] for key in (x, y) if key in found}
                if (ta[x] < ta[y]) != (tb[x] < tb[y]) and len(makers) == 2:
                    for key, other in ((x, y), (y, x)):
                        if key in found:
                            lean.setdefault(found[key]["maker"], [0, 0])[0 if tb[key] < tb[other] else 1] += 1
            if a["picked"] and b["picked"]:
                top += a["picked"][0] == b["picked"][0]
                top3 += b["picked"][0] in a["picked"][:3]
        n = len(both)
        print(f"  pairs in the same order: {same}/{ordered} = {same / max(ordered, 1):.0%} (a coin toss gets 50%)")
        print(f"  same best pick: {top}/{n} = {top / n:.0%}; {options.second}'s best in {options.first}'s top three: "
              f"{top3}/{n} = {top3 / n:.0%} (chance with 9 pictures: 11%, 33%)")
        print(f"  where they disagree about two makers' pictures, {options.second} put each maker higher / lower:")
        for maker, (higher, lower) in sorted(lean.items(), key=lambda item: -sum(item[1])):
            if higher + lower >= 10:
                print(f"    {maker:18} {higher:4} / {lower:<4} ({higher / (higher + lower):.0%} higher)")
    keys = sorted({key for answer in first + second for key in answer["shown"] if key in found})
    seen = [key for key in keys if any(key in answer["shown"] for answer in first)
            and any(key in answer["shown"] for answer in second)]
    if len(seen) >= 3:
        x, y = fit(seen, first)[0], fit(seen, second)[0]
        print(f"  whole ranking of the {len(seen)} pictures both have seen: rank correlation {rank_correlation(x, y):.2f} "
              f"(1 is the same order, 0 unrelated)")
        by_model = by_model_and_effort(seen, found)
        names = sorted(by_model)
        mx = [effort_mean(x, by_model[name]) for name in names]
        my = [effort_mean(y, by_model[name]) for name in names]
        print(f"  models by their pictures' average score, effort by effort: rank correlation {rank_correlation(mx, my):.2f}")
        if options.models:
            place_x = {names[i]: place for place, i in enumerate(np.argsort(mx)[::-1], 1)}
            place_y = {names[i]: place for place, i in enumerate(np.argsort(my)[::-1], 1)}
            print(f"\n  {'model':30} {options.first[:12]:>12} {options.second[:12]:>12}")
            for name in sorted(names, key=place_x.get):
                print(f"  {name:30} {place_x[name]:12} {place_y[name]:12}")


def check(options):
    """Every answer file is well formed. Pictures that are no longer on the site are fine: their model was removed."""
    found = pictures()
    problems, gone = [], 0
    files = [file for folder in (ANSWERS, JUDGES) if folder.exists() for file in sorted(folder.glob("*"))]
    for file in files:
        if file.suffix != ".jsonl" or not JUDGE.match(file.stem):
            problems.append(f"{file.name}: answer files are named <judge>.jsonl, lower-case letters, digits, dots and dashes")
            continue
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            where = f"{file.name}:{number}"
            if not line.strip():
                continue
            try:
                answer = json.loads(line)
            except json.JSONDecodeError as error:
                problems.append(f"{where}: not JSON ({error})")
                continue
            shown, picked = answer.get("shown") if isinstance(answer, dict) else None, answer.get("picked") if isinstance(answer, dict) else None
            if not isinstance(shown, list) or not isinstance(picked, list):
                problems.append(f"{where}: needs a shown list and a picked list")
                continue
            binned = answer.get("binned", [])
            if any(not isinstance(key, str) or not IMAGE.match(key) for key in shown):
                problems.append(f"{where}: shown has something that isn't a site picture path")
            elif len(shown) < 2 or len(set(shown)) != len(shown):
                problems.append(f"{where}: shown needs two or more different pictures")
            elif problem := answer_problem(shown, picked, binned):
                problems.append(f"{where}: {problem}")
            elif file.parent == JUDGES and not isinstance(answer.get("judge", {}).get("model"), str):
                problems.append(f"{where}: an AI judge's answer says which model gave it, under judge.model")
            gone += sum(key not in found for key in shown)
    for problem in problems:
        print(problem, file=sys.stderr)
    note = f" ({gone} mentions of pictures no longer on the site, which the ranking ignores)" if gone else ""
    print(f"Checked {len(files)} answer {'file' if len(files) == 1 else 'files'}: "
          f"{len(problems)} {'problem' if len(problems) == 1 else 'problems'}{note}")
    if problems:
        sys.exit(1)


def answer_problem(shown, picked, binned):
    if not isinstance(binned, list):
        return "binned must be a list"
    if len(set(picked)) != len(picked) or any(key not in shown for key in picked):
        return "picked must be different pictures from shown, best first"
    if len(set(binned)) != len(binned) or any(key not in shown or key in picked for key in binned):
        return "binned must be pictures from shown that weren't picked"
    if not picked and not binned:
        return "a grid needs a pick or a binned picture"
    return None


def binned_by(answers):
    return {key for answer in answers for key in answer.get("binned", [])}


class Ranker:
    """The judging sessions behind the page."""

    def __init__(self):
        self.lock = threading.Lock()

    def payload(self, judge, size):
        found = pictures()
        answers = {judge: found for judge, found in read_answers().items() if found}
        every = [answer for judge_answers in answers.values() for answer in judge_answers]
        # Only the judge's own answers choose their next grid, and nothing they've binned comes back.
        mine = answers.get(judge, [])
        keys = sorted(set(found) - binned_by(mine))
        result = state(keys, mine, size)
        grid = list(result["next"])
        random.shuffle(grid)
        return {
            "grid": [{"image": key, "subject": found[key]["subject"]} for key in grid],
            "mine": len(answers.get(judge, [])),
            "everyone": len(every),
            "judges": len(answers),
            "pictures": len(keys),
            "binned": len(found) - len(keys),
            "typical_range": result["typical_range"],
        }

    def answer(self, judge, shown, picked, binned):
        found = pictures()
        if len(set(shown)) != len(shown) or len(shown) < 2 or any(key not in found for key in shown):
            raise ValueError("unknown pictures shown")
        if problem := answer_problem(shown, picked, binned):
            raise ValueError(problem)
        file = answer_file(judge)
        file.parent.mkdir(parents=True, exist_ok=True)
        line = {"shown": shown, "picked": picked, **({"binned": binned} if binned else {}),
                "time": datetime.now(UTC).isoformat(timespec="seconds")}
        with file.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(line) + "\n")

    def undo(self, judge):
        """Take back the judge's last grid, and return it."""
        file = answer_file(judge)
        lines = file.read_text(encoding="utf-8").splitlines(keepends=True) if file.exists() else []
        if not lines:
            return None
        file.write_text("".join(lines[:-1]), encoding="utf-8")
        last = json.loads(lines[-1])
        found = pictures()
        return {"grid": [{"image": key, "subject": found[key]["subject"]} for key in last["shown"] if key in found],
                "picked": [key for key in last["picked"] if key in found],
                "binned": [key for key in last.get("binned", []) if key in found]}


def handler(ranker):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body, kind):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, value, status=200):
            self.send(status, json.dumps(value).encode(), "application/json")

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/":
                return self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/state":
                query = parse_qs(url.query)
                try:
                    judge = query["judge"][0]
                    answer_file(judge)
                    size = min(max(int(query.get("n", ["9"])[0]), 2), 16)
                except (KeyError, ValueError) as error:
                    return self.send_json({"error": str(error)}, 400)
                with ranker.lock:
                    return self.send_json(ranker.payload(judge, size))
            file = (SITE / url.path.lstrip("/")).resolve()
            kinds = {".png": "image/png", ".css": "text/css"}
            if file.is_relative_to(SITE) and file.suffix in kinds and file.is_file():
                return self.send(200, file.read_bytes(), kinds[file.suffix])
            self.send(404, b"not found", "text/plain")

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                judge, size = body["judge"], min(max(int(body.get("n", 9)), 2), 16)
                with ranker.lock:
                    if self.path == "/api/answer":
                        ranker.answer(judge, body["shown"], body["picked"], body.get("binned", []))
                        return self.send_json(ranker.payload(judge, size))
                    if self.path == "/api/undo":
                        return self.send_json({"restore": ranker.undo(judge), **ranker.payload(judge, size)})
                return self.send(404, b"not found", "text/plain")
            except (KeyError, ValueError, TypeError) as error:
                self.send_json({"error": str(error)}, 400)

    return Handler


def serve(options):
    server = ThreadingHTTPServer(("127.0.0.1", options.port), handler(Ranker()))
    print(f"Pick the best pictures at http://127.0.0.1:{options.port}/  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    serving = commands.add_parser("serve", help="open the page that asks for the best pictures")
    serving.add_argument("--port", type=int, default=8766)
    serving.set_defaults(run=serve)
    showing = commands.add_parser("show", help="print the ranking")
    showing.add_argument("--models", action="store_true", help="the AI judges' ranking, not people's")
    showing.set_defaults(run=show)
    comparing = commands.add_parser("compare", help="how far two judges, people or AI models, agree")
    comparing.add_argument("first", help="a judge: an answer file's name without .jsonl, such as gaz or claude-opus-5.5")
    comparing.add_argument("second")
    comparing.add_argument("--models", action="store_true", help="also list both judges' order of the models")
    comparing.set_defaults(run=compare)
    commands.add_parser("publish", help="write people's ranking and the AI judges' to site/").set_defaults(run=publish)
    commands.add_parser("check", help="make sure every answer file is well formed").set_defaults(run=check)
    options = parser.parse_args()
    options.run(options)


if __name__ == "__main__":
    main()
