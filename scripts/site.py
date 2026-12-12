#!/usr/bin/env python3
"""Add benchmark results to the GitHub Pages site in site/."""

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import shutil
import sys

from demo.runs import load_manifest, read_json

SITE = Path(__file__).resolve().parents[1] / "site"
RESULTS = SITE / "results.json"
MAKERS = {"codex": "OpenAI", "claude": "Anthropic", "agy": "Google", "grok": "xAI", "muse": "Meta"}
DEFAULT_COST_LABEL = "Estimated API cost"


def slug(text):
    return re.sub(r"[^a-z0-9.]+", "-", text.lower()).strip("-")


def load():
    return json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {"models": []}


def save(results):
    results["models"].sort(key=lambda model: (model["date"], model["name"]))
    check(results)
    RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def check(results):
    """Every image the JSON names exists, and every image in site/images is named."""
    named = set()
    for model in results["models"]:
        if model.get("video") and not model["video"].startswith("https://"):
            raise ValueError(f"{model['id']}: video must be an https:// URL")
        for run in model["runs"]:
            named.add(run["image"])
            if not (SITE / run["image"]).is_file():
                raise ValueError(f"{model['id']}: missing {run['image']}")
    for path in (SITE / "images").rglob("*"):
        if path.is_file() and path.relative_to(SITE).as_posix() not in named:
            raise ValueError(f"{path.relative_to(SITE)} is not in results.json; delete it")


def started(directory):
    """Run folders are named auto-paint-<epoch milliseconds>; fall back to the drawing's mtime."""
    match = re.fullmatch(r"auto-paint-(\d{13})", directory.name)
    stamp = int(match[1]) / 1000 if match else (directory / "drawing.png").stat().st_mtime
    return datetime.fromtimestamp(stamp, UTC).date().isoformat()


def video_offsets(timing, runs):
    if timing is None:
        return [None] * len(runs)
    data = json.loads(timing.read_text(encoding="utf-8"))
    entries = data["runs"]
    if [Path(entry["video"]).resolve() for entry in entries] != [run.video for run in runs]:
        raise ValueError(f"{timing} was built from a different list of runs than the manifest")
    return [max(0, int(entry["drawing_start_seconds"] - data["card_seconds"])) for entry in entries]


def add(options):
    settings, runs = load_manifest(options.manifest)
    names = {run.model for run in runs}
    if len(names) != 1:
        raise ValueError(f"A site entry is one model; the manifest has {sorted(names)}. Give the runs one title.")
    name = names.pop()
    model_id = options.id or settings.get("id") or slug(name)
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", model_id) or ".." in model_id:
        raise ValueError(f"Bad site id {model_id!r}: use lower-case letters, digits, dots and dashes")
    harness = runs[0].harness
    maker = options.maker or settings.get("maker") or MAKERS.get(harness)
    if not maker:
        raise ValueError(f"Pass --maker; there is no default for the {harness} harness")
    efforts = [run.effort or str(index) for index, run in enumerate(runs, 1)]
    if len(set(efforts)) != len(efforts):
        raise ValueError("Each run needs a different effort")

    results = load()
    previous = next((model for model in results["models"] if model["id"] == model_id), {})
    old_offsets = {run["effort"]: run["video_seconds"] for run in previous.get("runs", []) if "video_seconds" in run}
    for run in previous.get("runs", []):
        (SITE / run["image"]).unlink(missing_ok=True)
    images = SITE / "images" / model_id
    images.mkdir(parents=True, exist_ok=True)

    entries = []
    rows = settings["runs"]
    for row, run, effort, offset in zip(rows, runs, efforts, video_offsets(options.timing, runs), strict=True):
        directory = run.video.parent
        # review = false drops a self-review that failed for a reason outside the model's control.
        evaluation = read_json(directory / "evaluation.json") if row.get("review", True) else {}
        selection = read_json(directory / "selection.json")
        image = images / f"{effort}.png"
        shutil.copyfile(directory / "drawing.png", image)
        entry = {
            "effort": run.effort,
            "subject": selection.get("idea", {}).get("selected") or evaluation.get("intended_subject"),
            "category": selection.get("category", {}).get("selected"),
            "image": image.relative_to(SITE).as_posix(),
            "score": evaluation.get("score"),
            "judge": {key: evaluation[key] for key in ("description", "strength", "flaw", "flaw_severity")
                      if key in evaluation},
            # Some models sign off by repeating their description; that isn't a closing line.
            "comment": None if evaluation.get("line") == evaluation.get("description") else evaluation.get("line"),
            "elapsed_seconds": None if run.elapsed is None else round(run.elapsed, 1),
            "cost_usd": None if run.cost is None else round(run.cost, 4),
            "tokens": run.tokens,
            "command": run.command,
        }
        if run.cost_label != DEFAULT_COST_LABEL:
            entry["cost_label"] = run.cost_label
        if offset is None:
            offset = old_offsets.get(run.effort)
        if offset is not None:
            entry["video_seconds"] = offset
        entries.append({key: value for key, value in entry.items() if value not in (None, {})})

    model = {
        "id": model_id,
        "name": name,
        "maker": maker,
        "harness": harness,
        "date": min(started(run.video.parent) for run in runs),
        "tier": options.tier if options.tier is not None else settings.get("tier", previous.get("tier")),
        "paintrs_version": runs[0].paintrs_version,
        "video": options.video or previous.get("video"),
        "runs": entries,
    }
    results["models"] = [m for m in results["models"] if m["id"] != model_id] + [
        {key: value for key, value in model.items() if value is not None}]
    save(results)
    print(f"{'Updated' if previous else 'Added'} {model_id}: {len(entries)} runs")


def remove(options):
    results = load()
    model = next((model for model in results["models"] if model["id"] == options.id), None)
    if model is None:
        raise ValueError(f"No model {options.id}; known: {', '.join(m['id'] for m in results['models'])}")
    for run in model["runs"]:
        (SITE / run["image"]).unlink(missing_ok=True)
    folder = SITE / "images" / options.id
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
    results["models"].remove(model)
    save(results)
    print(f"Removed {options.id}")


def link(options):
    results = load()
    model = next((model for model in results["models"] if model["id"] == options.id), None)
    if model is None:
        raise ValueError(f"No model {options.id}; known: {', '.join(m['id'] for m in results['models'])}")
    if options.url:
        model["video"] = options.url
    else:
        model.pop("video", None)
    save(results)
    print(f"{options.id}: {options.url or 'video link removed'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    adding = commands.add_parser("add", help="add or replace one model from its demo manifest")
    adding.add_argument("manifest", type=Path)
    adding.add_argument("--timing", type=Path, help="the .timing.json written beside the model's video")
    adding.add_argument("--id", help="site id; defaults to the run title as a slug")
    adding.add_argument("--maker", help="who makes the model; defaults from the harness")
    adding.add_argument("--video", help="YouTube URL of the model's video")
    adding.add_argument("--tier", type=int,
                        help="1 for the maker's flagship line, then 2, 3... for cheaper lines; the page lists low tiers first")
    linking = commands.add_parser("link", help="set or clear a model's video URL")
    linking.add_argument("id")
    linking.add_argument("url", nargs="?")
    removing = commands.add_parser("remove", help="delete a model and its drawings from the site")
    removing.add_argument("id")
    commands.add_parser("check", help="check results.json against site/images")
    options = parser.parse_args()
    try:
        if options.command == "add":
            add(options)
        elif options.command == "link":
            link(options)
        elif options.command == "remove":
            remove(options)
        else:
            check(load())
            print("ok")
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"site: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
