#!/usr/bin/env python3
"""Collect the runs of models that were dropped, for the site's Dropped tab.

    dropped.py add RUNS_FOLDER --id ID --name NAME --maker MAKER --via "OpenRouter x/y" --dropped DATE

RUNS_FOLDER is a model's folder of runs (auto-paint/<maker>/<model>), whose
failed/ and dropped/ folders hold the runs that didn't count, each with the
log that ran it. For each run this copies the picture, if there is one, into
site/images/dropped/ID/ and drafts a dialogue from what the model said: what
it meant to draw, its commentary while drawing, how many of its Paint actions
failed, what a fresh session of it saw when shown the picture blind, and any
error that stopped it. The draft goes into site/dropped.json, to be edited by
hand; running add again keeps a run's edited lines, matched by its picture
or effort.
"""

import argparse
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
DROPPED = SITE / "dropped.json"
EFFORTS = ("low", "medium", "high", "xhigh", "max", "default")
NOISE = re.compile(r"^\s*(Compiling|Finished|Blocking|Running|warning|\[OpenH264\]|Paintrs |Model: |Output: |Choosing |"
                   r"Drawing: |Evaluating |Blind evaluation|Final review|Saved drawing|auto-paint: |$)")
# What the provider said when it stopped a run: a tagged API error, or OpenRouter finding nowhere to send it.
ERROR = re.compile(r'^\s*(\[[A-Za-z]+\] |\{"code"|No endpoints|Error: )')


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run_of(log):
    """The run folder a log ran, from its Output: line."""
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("Output: "):
            return Path(line[len("Output: "):].strip())
    return None


def draft(log, run, name, attempt):
    """A run's facts and a first draft of its dialogue."""
    text = log.read_text(encoding="utf-8", errors="replace").splitlines()
    selection = read_json(run / "selection.json")
    evaluation = read_json(run / "evaluation.json")
    benchmark = read_json(run / "benchmark.json")
    idea = selection.get("idea") or {}
    subject = idea.get("selected") if isinstance(idea, dict) else None
    opening = idea.get("opening") if isinstance(idea, dict) else None
    effort = next((part for part in log.stem.split("-") if part in EFFORTS), None)
    done = sum("Paintrs act (completed)" in line for line in text)
    failed = sum("Paintrs act (failed)" in line for line in text)
    screenshots = sum("Paintrs screenshot" in line for line in text)
    drawing = "Drawing: " in "\n".join(text)
    said, errors = [], []
    after_drawing = False
    for line in text:
        if line.startswith("Drawing: "):
            after_drawing = True
            continue
        if not after_drawing or NOISE.match(line):
            continue
        (errors if ERROR.search(line) else said).append(line.strip())
    seconds = benchmark.get("elapsed_seconds") or benchmark.get("seconds")
    lines = []
    if opening:
        lines.append({"who": "model", "text": opening})
    lines += [{"who": "model", "text": line} for line in (said if len(said) <= 6 else said[:3] + said[-3:])]
    if done or failed:
        lines.append({"who": "stage", "text": f"{done + failed} Paint actions, {failed} of them failed"
                      + (f", {round(seconds / 60)} minutes" if seconds else "")})
    lines += [{"who": "provider", "text": line} for line in errors[-1:]]
    if evaluation.get("description"):
        lines.append({"who": "reviewer", "text": evaluation["description"]})
        if evaluation.get("score") is not None:
            lines.append({"who": "reviewer", "text": f"{evaluation['score']}/10."})
    return {
        "effort": effort,
        "attempt": attempt,
        "subject": subject,
        "started_drawing": drawing,
        "actions": done + failed,
        "failed_actions": failed,
        "screenshots": screenshots,
        "seconds": round(seconds) if seconds else None,
        "score": evaluation.get("score"),
        "lines": lines,
    }


def add(options):
    folder = Path(options.folder)
    found = read_json(DROPPED) or {"models": []}
    previous = next((model for model in found["models"] if model["id"] == options.id), {})
    old_runs = {(run.get("effort"), run.get("attempt")): run for run in previous.get("runs", [])}
    images = SITE / "images" / "dropped" / options.id
    runs = []
    logs = []
    for place in ("failed", "dropped"):
        for log in (folder / place).glob("*.log") if (folder / place).is_dir() else []:
            run = run_of(log)
            if run is not None and (folder / place / run.name).is_dir():
                logs.append((run.name, place, log))
    attempts = {}
    for name, place, log in sorted(logs):  # run folders are named by start time
        run = folder / place / name
        effort = next((part for part in log.stem.split("-") if part in EFFORTS), None)
        attempts[effort] = attempts.get(effort, 0) + 1
        if True:
            entry = draft(log, run, options.name, attempts[effort])
            entry["counted"] = place == "dropped"  # the one good run of a model with too few
            picture = run / "drawing.png"
            if picture.exists() and entry["actions"]:
                images.mkdir(parents=True, exist_ok=True)
                stem = f"{entry['effort'] or 'run'}" + (f"-{entry['attempt']}" if entry["attempt"] > 1 else "")
                shutil.copyfile(picture, images / f"{stem}.png")
                entry["image"] = f"images/dropped/{options.id}/{stem}.png"
            old = old_runs.get((entry["effort"], entry["attempt"]))
            if old and old.get("edited"):
                entry["lines"], entry["edited"] = old["lines"], True
            runs.append(entry)
    order = {effort: i for i, effort in enumerate(EFFORTS)}
    runs.sort(key=lambda run: (order.get(run["effort"], 9), run["attempt"]))
    model = {
        **previous,
        "id": options.id, "name": options.name, "maker": options.maker, "via": options.via,
        "dropped": options.dropped, "runs": runs,
    }
    model.setdefault("why", "")
    found["models"] = [m for m in found["models"] if m["id"] != options.id] + [model]
    found["models"].sort(key=lambda m: (m["dropped"], m["name"]))
    DROPPED.write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{options.name}: {len(runs)} runs, {sum('image' in run for run in runs)} pictures")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    adding = commands.add_parser("add", help="draft a dropped model's entry from its runs folder")
    adding.add_argument("folder")
    adding.add_argument("--id", required=True)
    adding.add_argument("--name", required=True)
    adding.add_argument("--maker", required=True)
    adding.add_argument("--via", required=True, help="how it was run, such as OpenRouter google/gemma-4-31b-it")
    adding.add_argument("--dropped", required=True, help="the date it was dropped, YYYY-MM-DD")
    adding.set_defaults(run=add)
    options = parser.parse_args()
    options.run(options)


if __name__ == "__main__":
    main()
