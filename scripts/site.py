#!/usr/bin/env python3
"""Add benchmark results to the GitHub Pages site in site/."""

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import shutil
import subprocess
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
    makers = results.get("makers", {})
    for maker, info in makers.items():
        if info.get("logo") and not (SITE / info["logo"]).is_file():
            raise ValueError(f"{maker}: missing logo {info['logo']}")
    for model in results["models"]:
        if model["maker"] not in makers:
            raise ValueError(f"{model['id']}: maker {model['maker']!r} is not under makers in results.json")
        if "released" in model and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", model["released"]):
            raise ValueError(f"{model['id']}: released must be YYYY-MM-DD")
        for run in model["runs"]:
            if run.get("video") and not run["video"].startswith("https://"):
                raise ValueError(f"{model['id']}: video must be an https:// URL")
            if run.get("video") and "video_seconds" not in run:
                raise ValueError(f"{model['id']}: {run['image']} has a video but no time in it")
            named.add(run["image"])
            if not (SITE / run["image"]).is_file():
                raise ValueError(f"{model['id']}: missing {run['image']}")
    # Dropped models' pictures are listed in dropped.json instead.
    dropped = SITE / "dropped.json"
    if dropped.is_file():
        for model in json.loads(dropped.read_text(encoding="utf-8"))["models"]:
            for run in model["runs"]:
                if run.get("image"):
                    named.add(run["image"])
                    if not (SITE / run["image"]).is_file():
                        raise ValueError(f"dropped {model['id']}: missing {run['image']}")
    for path in (SITE / "images").rglob("*"):
        if path.is_file() and path.relative_to(SITE).as_posix() not in named:
            listed = "dropped.json" if path.relative_to(SITE / "images").parts[0] == "dropped" else "results.json"
            raise ValueError(f"{path.relative_to(SITE)} is not in {listed}; delete it")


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
    # A run already on the site keeps its video link; the effort and wall-clock time pick out the same run.
    same_run = {(run.get("effort"), run.get("elapsed_seconds")): run for run in previous.get("runs", [])}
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
            "comment": evaluation.get("line"),
            "elapsed_seconds": None if run.elapsed is None else round(run.elapsed, 1),
            "cost_usd": None if run.cost is None else round(run.cost, 4),
            "tokens": run.tokens,
            "command": run.command,
        }
        if evaluation.get("reaction") == "mismatch":
            entry["mismatch"] = True  # the closing line is what the reviewer saw instead
        if run.cost_label != DEFAULT_COST_LABEL:
            entry["cost_label"] = run.cost_label
        old = same_run.get((entry["effort"], entry["elapsed_seconds"]), {})
        if offset is None:
            offset = old.get("clip_seconds")
        entry["clip_seconds"] = offset  # where the run starts in the model's own video file
        if old.get("video"):  # the upload still shows this run, even if its own video has been rebuilt
            entry["video"], entry["video_seconds"] = old["video"], old["video_seconds"]
        entries.append({key: value for key, value in entry.items() if value not in (None, {})})

    model = {
        "id": model_id,
        "name": name,
        "maker": maker,
        "harness": harness,
        "date": min(started(run.video.parent) for run in runs),
        # When the model came out, for the release order; the date above is when it was tested.
        "released": options.released or settings.get("released") or previous.get("released"),
        # The line it belongs to, such as "GPT Sol": its versions in release order show the line's progress.
        "family": options.family or settings.get("family") or previous.get("family"),
        "tier": options.tier if options.tier is not None else settings.get("tier", previous.get("tier")),
        "paintrs_version": runs[0].paintrs_version,
        "runs": entries,
    }
    results.setdefault("makers", {}).setdefault(maker, {})  # its logo, if any, is added by hand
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
    for run in model["runs"]:
        if options.url:
            if "clip_seconds" not in run:
                raise ValueError(f"{options.id}: re-add it with --timing so each run's start is known")
            run["video"], run["video_seconds"] = options.url, run["clip_seconds"]
        else:
            run.pop("video", None)
            run.pop("video_seconds", None)
    save(results)
    print(f"{options.id}: {options.url or 'video link removed'}")


def version(model):
    """The version number in a model's name, such as (6, 3) for "GPT-6.3 Astra"."""
    match = re.search(r"\d+(?:\.\d+)*", model["name"])
    return tuple(int(part) for part in (match[0] if match else "0").split("."))


def page_order(models):
    """The page's default order (defaultOrder in site/app.js): makers by their latest test,
    then flagship lines first, newest version first."""
    latest = {}
    for model in models:
        latest[model["maker"]] = max(latest.get(model["maker"], ""), model["date"])
    width = max(len(version(model)) for model in models)
    order = sorted(models, key=lambda model: (  # missing version parts count as 0, as in app.js: 6 is 6.0
        model["maker"], model.get("tier", 99), [-number for number in version(model)] + [0] * width, model["name"]))
    return sorted(order, key=lambda model: latest[model["maker"]], reverse=True)  # stable, so ties keep the order above


def stamp(seconds):
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def compile_videos(options):
    """Join the videos of models with pictures not on YouTube yet, in page order, and record where each picture starts."""
    from demo.video import FPS, chapter_file, ffmpeg, probe  # needs Pillow, which the site build doesn't

    output = options.output.resolve()
    description = output.with_suffix(".txt")
    if output.suffix.lower() != ".mp4" or output.exists() or description.exists():
        raise ValueError(f"Choose an unused .mp4 output filename ({output})")
    results = load()
    order = [model for model in page_order(results["models"]) if any(not run.get("video") for run in model["runs"])]
    if not order:
        raise ValueError("Every picture already has a video")
    unknown = [model["id"] for model in order if any("clip_seconds" not in run for run in model["runs"])]
    if unknown:
        raise ValueError(f"Re-add with --timing so each run's start is known: {', '.join(unknown)}")
    videos = [options.videos.resolve() / f"auto-paint-{model['id']}.mp4" for model in order]
    missing = [video.name for video in videos if not video.is_file()]
    if missing:
        raise ValueError(f"No video in {options.videos} for: {', '.join(missing)}")

    starts, chapters, frames = [], [], 0
    for model, video in zip(order, videos, strict=True):
        info = probe(video)
        picture = next(stream for stream in info["streams"] if stream["codec_type"] == "video")
        if picture["r_frame_rate"] != f"{FPS}/1":
            raise ValueError(f"{video.name} is not {FPS} fps")
        starts.append(frames)
        # Each model's own chapters, moved along; its install card becomes the model's chapter.
        for index, chapter in enumerate(info["chapters"]):
            title = model["name"] if index == 0 else chapter["tags"]["title"]
            chapters.append((title, frames + round(float(chapter["start_time"]) * FPS)))
        frames += int(picture["nb_frames"])

    playlist = output.with_name(output.stem + ".concat.txt")
    chapter_data = output.with_name(output.stem + ".ffmeta")
    with playlist.open("w", encoding="utf-8", newline="\n") as clips:
        clips.write("ffconcat version 1.0\n")
        for video, start, end in zip(videos, starts, starts[1:] + [frames], strict=True):
            clips.write(f"file '{video}'\nduration {(end - start) / FPS:.9f}\n")
    chapter_file(chapter_data, chapters, frames)
    try:
        ffmpeg("-f", "concat", "-safe", 0, "-i", playlist, "-f", "ffmetadata", "-i", chapter_data,
               "-map", "0:v:0", "-map", "0:a:0", "-map_metadata", 1, "-map_chapters", 1,
               "-c", "copy", "-movflags", "+faststart", output)
    finally:
        playlist.unlink()
        chapter_data.unlink()
    streams = {stream["codec_type"]: stream for stream in probe(output)["streams"]}
    if int(streams["video"]["nb_frames"]) != frames:
        raise ValueError(f"Expected {frames} frames in {output.name}, got {streams['video']['nb_frames']}")
    if abs(float(streams["audio"]["duration"]) - frames / FPS) > 0.5:
        raise ValueError(f"The sound in {output.name} has drifted: {streams['audio']['duration']}s of {frames / FPS}s")

    for model, start in zip(order, starts, strict=True):
        for run in model["runs"]:
            if not run.get("video"):
                run["video_seconds"] = start // FPS + run["clip_seconds"]
    save(results)

    lines = [f"{stamp(start / FPS)} {model['name']}" for model, start in zip(order, starts, strict=True)]
    description.write_text(f"""Title: {len(order)} AI {"model draws" if len(order) == 1 else "models draw"} in a Windows 98 paint program | Auto Paint

Each model drew one picture at each reasoning effort in Paintrs, a Windows 98 style paint program, using only mouse and keyboard tools and screenshots. It chose each subject itself. At the end of each run it looks at the finished picture in a fresh session, without being told what it was meant to be, rates it out of 10 and says one last line about it. The rating is only there to set the tone of that line.

Quiet stretches play at 8x speed. Narration plays at normal speed.

{chr(10).join(lines)}

All results, with a link to each picture's place in this video: https://bitplane.github.io/auto-paint/
Auto Paint: https://github.com/bitplane/auto-paint
Paintrs: https://github.com/bitplane/paintrs
""", encoding="utf-8")
    print(f"{output}: {len(order)} models, {stamp(frames / FPS)}")
    print(f"{description}: {len(description.read_text(encoding='utf-8'))} characters")


def link_compilation(options):
    """Give the joined video's URL to the pictures compile put in it."""
    results = load()
    joined = [run for model in results["models"] for run in model["runs"]
              if "video_seconds" in run and not run.get("video")]
    if not joined:
        raise ValueError("No pictures are waiting for a joined video; run compile first")
    for run in joined:
        run["video"] = options.url
    save(results)
    print(f"{options.url}: {len(joined)} pictures")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    adding = commands.add_parser("add", help="add or replace one model from its demo manifest")
    adding.add_argument("manifest", type=Path)
    adding.add_argument("--timing", type=Path, help="the .timing.json written beside the model's video")
    adding.add_argument("--id", help="site id; defaults to the run title as a slug")
    adding.add_argument("--maker", help="who makes the model; defaults from the harness")
    adding.add_argument("--family", help='the line the model belongs to, such as "GPT Sol"; kept from the site when left out')
    adding.add_argument("--released", help="the model's release date, YYYY-MM-DD; kept from the site when left out")
    adding.add_argument("--tier", type=int,
                        help="1 for the maker's flagship line, then 2, 3... for cheaper lines; the page lists low tiers first")
    linking = commands.add_parser("link", help="set or clear the video of a model that has one to itself")
    linking.add_argument("id")
    linking.add_argument("url", nargs="?")
    compiling = commands.add_parser("compile", help="join the videos of models whose pictures have no video yet, recording each picture's start")
    compiling.add_argument("videos", type=Path, help="folder holding auto-paint-<id>.mp4 for every model")
    compiling.add_argument("output", type=Path, help="the joined .mp4; a YouTube description is written beside it")
    compilation = commands.add_parser("link-compilation", help="set the joined video's URL on the pictures compile put in it")
    compilation.add_argument("url")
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
        elif options.command == "compile":
            compile_videos(options)
        elif options.command == "link-compilation":
            link_compilation(options)
        else:
            check(load())
            print("ok")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"site: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
