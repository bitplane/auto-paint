#!/usr/bin/env python3
"""Build the GitHub Pages site in site/ from the runs in runs/.

Each model is a folder, runs/<model id>/, holding a model.toml and one folder
per run, as Auto Paint wrote it: drawing.png, benchmark.json,
evaluation.json, selection.json and usage.json. A run can add a run.toml
for its video and anything its files get wrong. `build` turns all of that
into site/results.json and site/images/, which are never committed.
"""

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

from demo.runs import load_manifest, read_json, read_run

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
MAKER_LOGOS = RUNS / "makers.toml"
SITE = ROOT / "site"
RESULTS = SITE / "results.json"
IMAGES = SITE / "images"
DROPPED = "dropped"  # site/images/dropped/ is committed: dropped.json lists it
MAKERS = {"codex": "OpenAI", "claude": "Anthropic", "agy": "Google", "grok": "xAI", "muse": "Meta"}
DEFAULT_COST_LABEL = "Estimated API cost"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
NAME = re.compile(r"[a-z0-9][a-z0-9.-]*")  # model ids and run folder names
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
RUN_FILES = ("drawing.png", "benchmark.json", "evaluation.json", "selection.json", "usage.json")

# What run.toml may say. video is a link to the run being drawn, its own upload or a compilation,
# and seconds where in it the run starts. clip_seconds is the run's start in its model's video
# file, for site.py compile. The rest overrides what the run's own files say, for runs recorded
# before those files had it.
VIDEO_FIELDS = {"video": str, "seconds": int, "clip_seconds": int}
RUN_FIELDS = VIDEO_FIELDS | {
    "review": bool,  # false drops a self-review that failed for a reason outside the model's control
    "effort": str, "harness": str, "model_arg": str, "command": str, "paintrs_version": str,
    "elapsed_seconds": (int, float), "cost_usd": (int, float), "cost_label": str,
    "pricing": dict, "tokens": dict,
}
# What model.toml may say. Pricing, cost_label and paintrs_version are defaults for its runs.
MODEL_FIELDS = {
    "name": str, "maker": str, "family": str, "released": str, "tier": int,
    "pricing": dict, "cost_label": str, "paintrs_version": str,
}


def slug(text):
    return re.sub(r"[^a-z0-9.]+", "-", text.lower()).strip("-")


def image_name(run_folder):
    return run_folder.removeprefix("auto-paint-") + ".png"


def read_toml(path, fields, problems):
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        problems.append(f"{path.relative_to(ROOT)}: {error}")
        return {}
    for key, value in data.items():
        if key not in fields:
            problems.append(f"{path.relative_to(ROOT)}: unknown setting {key!r}; known: {', '.join(fields)}")
        elif not isinstance(value, fields[key]) or isinstance(value, bool) and fields[key] is not bool:
            problems.append(f"{path.relative_to(ROOT)}: {key} has the wrong type")
    return data


def toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return json.dumps(value, ensure_ascii=False)  # JSON's string escapes are TOML's too


def write_toml(path, data):
    lines = [f"{key} = {toml_value(value)}" for key, value in data.items() if not isinstance(value, dict)]
    for key, table in data.items():
        if isinstance(table, dict):
            lines += ["", f"[{key}]"] + [f"{name} = {toml_value(value)}" for name, value in table.items()]
    path.write_text("\n".join(lines).lstrip("\n") + "\n", encoding="utf-8")


def started(directory):
    """Run folders are named auto-paint-<epoch milliseconds>; fall back to the drawing's mtime."""
    match = re.fullmatch(r"auto-paint-(\d{13})", directory.name)
    stamp = int(match[1]) / 1000 if match else (directory / "drawing.png").stat().st_mtime
    return datetime.fromtimestamp(stamp, UTC).date().isoformat()


def effort_order(entry):
    return EFFORTS.index(entry["effort"]) if entry.get("effort") in EFFORTS else len(EFFORTS)


def read_entry(model_id, model, folder, problems):
    """One run's entry in results.json, or None if it has problems."""
    where = folder.relative_to(ROOT)
    if not NAME.fullmatch(folder.name):
        problems.append(f"{where}: name run folders with lower-case letters, digits, dots and dashes")
        return None
    if not (folder / "drawing.png").is_file():
        problems.append(f"{where}: no drawing.png")
        return None
    extra = read_toml(folder / "run.toml", RUN_FIELDS, problems)
    if extra.get("video") and not extra["video"].startswith("https://"):
        problems.append(f"{where}/run.toml: video must be an https:// URL")
    row = {key: model[key] for key in ("pricing", "cost_label") if key in model}
    row |= {key: value for key, value in extra.items() if key not in VIDEO_FIELDS}
    row |= {"directory": folder.name, "title": model["name"]}
    try:
        run = read_run(row, folder.parent, model.get("paintrs_version"), need_video=False)
    except (ValueError, KeyError, TypeError) as error:
        problems.append(f"{where}: {error}")
        return None
    if run.effort is not None and run.effort not in EFFORTS:
        problems.append(f"{where}: effort {run.effort!r} is not one of {', '.join(EFFORTS)}")
    evaluation = read_json(folder / "evaluation.json") if row.get("review", True) else {}
    selection = read_json(folder / "selection.json")
    entry = {
        "effort": run.effort,
        "subject": selection.get("idea", {}).get("selected") or evaluation.get("intended_subject"),
        "category": selection.get("category", {}).get("selected"),
        "image": f"images/{model_id}/{image_name(folder.name)}",
        "score": evaluation.get("score"),
        "judge": {key: evaluation[key] for key in ("description", "strength", "flaw", "flaw_severity")
                  if key in evaluation},
        "comment": evaluation.get("line"),
        "elapsed_seconds": None if run.elapsed is None else round(run.elapsed, 1),
        "cost_usd": None if run.cost is None else round(run.cost, 4),
        "tokens": run.tokens,
        "command": run.command,
        "harness": run.harness,
        "paintrs_version": run.paintrs_version,
        "clip_seconds": extra.get("clip_seconds"),  # where the run starts in its model's own video file
        "video": extra.get("video"),
        "video_seconds": extra.get("seconds"),
    }
    if evaluation.get("reaction") == "mismatch":
        entry["mismatch"] = True  # the closing line is what the reviewer saw instead
    if run.cost_label != DEFAULT_COST_LABEL:
        entry["cost_label"] = run.cost_label
    return {key: value for key, value in entry.items() if value not in (None, {})}, run


def collect():
    """Read runs/ into results.json's shape. Returns (results, {image: run folder}); raises on any problem."""
    problems, models, folders = [], [], {}
    try:
        makers = tomllib.loads(MAKER_LOGOS.read_text(encoding="utf-8")) if MAKER_LOGOS.is_file() else {}
    except tomllib.TOMLDecodeError as error:
        problems.append(f"{MAKER_LOGOS.relative_to(ROOT)}: {error}")
        makers = {}
    for directory in sorted(path for path in RUNS.iterdir() if path.is_dir()) if RUNS.is_dir() else []:
        where = directory.relative_to(ROOT)
        if not NAME.fullmatch(directory.name) or ".." in directory.name:
            problems.append(f"{where}: name model folders with lower-case letters, digits, dots and dashes")
            continue
        if not (directory / "model.toml").is_file():
            problems.append(f"{where}: no model.toml")
            continue
        model = read_toml(directory / "model.toml", MODEL_FIELDS, problems)
        if not model.get("name"):
            problems.append(f"{where}/model.toml: needs a name")
            continue
        if "released" in model and not DAY.fullmatch(model["released"]):
            problems.append(f"{where}/model.toml: released must be YYYY-MM-DD")
        entries = []
        for folder in sorted(path for path in directory.iterdir() if path.is_dir()):
            if found := read_entry(directory.name, model, folder, problems):
                entries.append((*found, folder))
        if not entries:
            problems.append(f"{where}: no runs")
            continue
        entries.sort(key=lambda found: (effort_order(found[0]), found[2].name))
        images = [entry["image"] for entry, _, _ in entries]
        if len(set(images)) != len(images):
            problems.append(f"{where}: two run folders make the same picture name")
        first = entries[0][1]
        maker = model.get("maker") or MAKERS.get(first.harness)
        if not maker:
            problems.append(f"{where}/model.toml: needs a maker; there is no default for the {first.harness} harness")
            continue
        models.append({key: value for key, value in {
            "id": directory.name,
            "name": model["name"],
            "maker": maker,
            "date": min(started(folder) for _, _, folder in entries),  # when it was tested
            "released": model.get("released"),  # when it came out, for the release order
            "family": model.get("family"),  # its line, such as "GPT Sol": versions in release order
            "tier": model.get("tier"),  # 1 for the maker's flagship line, then 2, 3... for cheaper lines
            "runs": [entry for entry, _, _ in entries],
        }.items() if value is not None})
        folders |= {entry["image"]: folder for entry, _, folder in entries}
    if problems:
        raise ValueError("\n".join(problems))
    models.sort(key=lambda model: (model["date"], model["name"]))
    used = {model["maker"] for model in models}
    return {"makers": {maker: makers.get(maker, {}) for maker in sorted(used | set(makers))}, "models": models}, folders


def build(quiet=False):
    """Write site/results.json and copy the drawings to site/images/, removing pictures no run makes any more."""
    results, folders = collect()
    for maker, info in results["makers"].items():
        if info.get("logo") and not (SITE / info["logo"]).is_file():
            raise ValueError(f"{MAKER_LOGOS.relative_to(ROOT)}: {maker}'s logo {info['logo']} is not in site/")
    for image, folder in folders.items():
        target = SITE / image
        source = (folder / "drawing.png").read_bytes()
        if not target.is_file() or target.read_bytes() != source:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source)
    if IMAGES.is_dir():
        for directory in IMAGES.iterdir():
            if directory.is_dir() and directory.name != DROPPED:
                for path in directory.iterdir():
                    if path.relative_to(SITE).as_posix() not in folders:
                        path.unlink()
                if not any(directory.iterdir()):
                    directory.rmdir()
    text = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
    if not RESULTS.is_file() or RESULTS.read_text(encoding="utf-8") != text:
        RESULTS.write_text(text, encoding="utf-8")
    check_dropped()
    if not quiet:
        runs = sum(len(model["runs"]) for model in results["models"])
        print(f"Built {len(results['models'])} models, {runs} runs into {RESULTS.relative_to(ROOT)}")
    return results, folders


def check_dropped():
    """Every picture dropped.json names is in site/images/dropped/, and nothing else is."""
    named = set()
    dropped = SITE / "dropped.json"
    if dropped.is_file():
        for model in json.loads(dropped.read_text(encoding="utf-8"))["models"]:
            for run in model["runs"]:
                if run.get("image"):
                    named.add(run["image"])
                    if not (SITE / run["image"]).is_file():
                        raise ValueError(f"dropped {model['id']}: missing {run['image']}")
    for path in (IMAGES / DROPPED).rglob("*"):
        if path.is_file() and path.relative_to(SITE).as_posix() not in named:
            raise ValueError(f"{path.relative_to(SITE)} is not in dropped.json; delete it")


def video_offsets(timing, runs):
    if timing is None:
        return [None] * len(runs)
    data = json.loads(timing.read_text(encoding="utf-8"))
    entries = data["runs"]
    if [Path(entry["video"]).resolve() for entry in entries] != [run.video for run in runs]:
        raise ValueError(f"{timing} was built from a different list of runs than the manifest")
    return [max(0, int(entry["drawing_start_seconds"] - data["card_seconds"])) for entry in entries]


def store_runs(directory, model, rows, runs, offsets):
    """Write model.toml, and copy each manifest run's files into a folder of its own with what
    the manifest row says that the files don't."""
    problems = []
    # Prices shared by every run, and not contradicting the model's, go in model.toml.
    for key in ("pricing", "cost_label"):
        values = [row.get(key) for row in rows]
        if values[0] is not None and values.count(values[0]) == len(values) and model.get(key, values[0]) == values[0]:
            model[key] = values[0]
    # Each run is stored under its folder's name, so two runs with the same name would overwrite one another.
    # Runs started in parallel can be named for the same millisecond.
    names = [run.video.parent.name for run in runs]
    if clashes := sorted({name for name in names if names.count(name) > 1}):
        raise ValueError(f"two runs in the manifest share a folder name, {', '.join(clashes)}: rename one, "
                         "such as a millisecond later, before adding them")
    directory.mkdir(parents=True, exist_ok=True)
    write_toml(directory / "model.toml", model)

    for row, run, offset in zip(rows, runs, offsets, strict=True):
        source = run.video.parent
        target = directory / source.name
        target.mkdir(exist_ok=True)
        for file in RUN_FILES:
            if (source / file).is_file():
                shutil.copyfile(source / file, target / file)
        metadata, report = read_json(source / "benchmark.json"), read_json(source / "usage.json")
        options = metadata.get("options", {})
        recorded = {  # what read_run finds in the run's own files
            "effort": options.get("effort"), "harness": report.get("backend") or options.get("harness"),
            "model_arg": options.get("model") or report.get("model"), "elapsed_seconds": metadata.get("elapsed_seconds"),
        }
        extra = {key: value for key, value in row.items()
                 if key not in ("directory", "title") and model.get(key) != value and recorded.get(key) != value}
        if "paintrs_version" not in metadata and "paintrs_version" not in extra:
            extra["paintrs_version"] = run.paintrs_version  # from the manifest's default
        # A run already on YouTube keeps its link, even if its own video has been rebuilt.
        old = read_toml(target / "run.toml", RUN_FIELDS, problems)
        extra |= {key: old[key] for key in VIDEO_FIELDS if key in old}
        if offset is not None:
            extra["clip_seconds"] = offset
        if extra:
            write_toml(target / "run.toml", extra)
        else:
            (target / "run.toml").unlink(missing_ok=True)
    if problems:
        raise ValueError("\n".join(problems))


def add(options):
    """Copy a manifest's runs into runs/<id>/ and write the model's model.toml, then build."""
    settings, runs = load_manifest(options.manifest)
    names = {run.model for run in runs}
    if len(names) != 1:
        raise ValueError(f"A site entry is one model; the manifest has {sorted(names)}. Give the runs one title.")
    name = names.pop()
    model_id = options.id or settings.get("id") or slug(name)
    if not NAME.fullmatch(model_id) or ".." in model_id:
        raise ValueError(f"Bad site id {model_id!r}: use lower-case letters, digits, dots and dashes")
    directory = RUNS / model_id
    problems = []
    model = read_toml(directory / "model.toml", MODEL_FIELDS, problems)
    if problems:
        raise ValueError("\n".join(problems))
    harness = runs[0].harness
    maker = options.maker or settings.get("maker") or model.get("maker") or MAKERS.get(harness)
    if not maker:
        raise ValueError(f"Pass --maker; there is no default for the {harness} harness")
    model |= {key: value for key, value in {
        "name": name,
        "maker": maker,
        "family": options.family or settings.get("family"),
        "released": options.released or settings.get("released"),
        "tier": options.tier if options.tier is not None else settings.get("tier"),
    }.items() if value is not None}

    store_runs(directory, model, settings["runs"], runs, video_offsets(options.timing, runs))
    build(quiet=True)
    print(f"Added {len(runs)} runs to {directory.relative_to(ROOT)}")


def set_video(folder, **values):
    """Change a run's video settings in its run.toml; a value of None removes the setting."""
    path = folder / "run.toml"
    problems = []
    extra = read_toml(path, RUN_FIELDS, problems)
    if problems:
        raise ValueError("\n".join(problems))
    for key, value in values.items():
        if value is None:
            extra.pop(key, None)
        else:
            extra[key] = value
    if extra:
        write_toml(path, extra)
    else:
        path.unlink(missing_ok=True)


def link(options):
    results, folders = collect()
    model = next((model for model in results["models"] if model["id"] == options.id), None)
    if model is None:
        raise ValueError(f"No model {options.id}; known: {', '.join(m['id'] for m in results['models'])}")
    # Only runs added with --timing are in the model's own video; contributed runs keep theirs.
    runs = [run for run in model["runs"] if "clip_seconds" in run]
    if not runs:
        raise ValueError(f"{options.id}: re-add it with --timing so each run's start in its video is known")
    for run in runs:
        if options.url:
            set_video(folders[run["image"]], video=options.url, seconds=run["clip_seconds"])
        else:
            set_video(folders[run["image"]], video=None, seconds=None)
    build(quiet=True)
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
    results, folders = collect()
    waiting = [run for model in results["models"] for run in model["runs"] if "video_seconds" in run and not run.get("video")]
    if waiting:
        raise ValueError(f"{len(waiting)} pictures are waiting for the last compilation's URL: run link-compilation first")

    # Runs added with --timing know their start in their model's video file. Contributed runs
    # bring their own video or go without, so they are never in a compilation.
    def unlinked(model):
        return [run for run in model["runs"] if not run.get("video") and "clip_seconds" in run]

    order = [model for model in page_order(results["models"]) if unlinked(model)]
    if not order:
        raise ValueError("No picture is waiting for a video; only runs added with --timing go in a compilation")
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
        for run in unlinked(model):
            set_video(folders[run["image"]], seconds=start // FPS + run["clip_seconds"])
    build(quiet=True)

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
    results, folders = collect()
    joined = [run for model in results["models"] for run in model["runs"]
              if "video_seconds" in run and not run.get("video")]
    if not joined:
        raise ValueError("No pictures are waiting for a joined video; run compile first")
    for run in joined:
        set_video(folders[run["image"]], video=options.url)
    build(quiet=True)
    print(f"{options.url}: {len(joined)} pictures")


def review(options):
    """Print a Markdown table of the runs a branch adds, changes or removes since options.base, for a pull request."""
    changed = subprocess.run(["git", "diff", "--name-only", f"{options.base}...HEAD", "--", "runs/"],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    folders = sorted({Path(*Path(name).parts[:3]) for name in changed if len(Path(name).parts) >= 4})
    settings = sorted({name for name in changed if len(Path(name).parts) == 3 or Path(name).name == "makers.toml"})
    results, found = collect()
    runs = {found[run["image"]].relative_to(ROOT): (model, run) for model in results["models"] for run in model["runs"]}
    print(f"### Runs in this branch\n\n{len(folders)} run {'folder' if len(folders) == 1 else 'folders'} changed.\n")
    if folders:
        print("| Picture | Model | Effort | Subject | Auto Paint | Paintrs | Time | Cost | Video |")
        print("|---|---|---|---|---|---|---|---|---|")
    for folder in folders:
        if folder not in runs:
            print(f"| | removed: `{folder.as_posix()}` | | | | | | | |")
            continue
        model, run = runs[folder]
        benchmark = read_json(ROOT / folder / "benchmark.json")
        picture = f'<img src="{options.pictures}{folder.as_posix()}/drawing.png" width="180">' if options.pictures else ""
        cells = [picture, model["name"], run.get("effort") or "default", run.get("subject", ""),
                 benchmark.get("auto_paint_version", "not recorded"), run.get("paintrs_version", ""),
                 f"{run['elapsed_seconds']:.0f}s" if "elapsed_seconds" in run else "",
                 f"${run['cost_usd']:.3f}" if "cost_usd" in run else "",
                 f"[link]({run['video']})" if run.get("video") else "none"]
        print("| " + " | ".join(str(cell).replace("|", "\\|") for cell in cells) + " |")
    if settings:
        print("\nSettings changed: " + ", ".join(f"`{name}`" for name in settings))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="write site/results.json and site/images/ from runs/")
    commands.add_parser("check", help="check runs/ without writing anything")
    reviewing = commands.add_parser("review", help="list the runs a branch changes, as Markdown for a pull request")
    reviewing.add_argument("base", help="the commit the branch started from")
    reviewing.add_argument("--pictures", help="URL prefix that a run's drawing.png path is added to, to show the pictures")
    adding = commands.add_parser("add", help="copy a demo manifest's runs into runs/<id>/")
    adding.add_argument("manifest", type=Path)
    adding.add_argument("--timing", type=Path, help="the .timing.json written beside the model's video")
    adding.add_argument("--id", help="site id; defaults to the run title as a slug")
    adding.add_argument("--maker", help="who makes the model; defaults from the harness")
    adding.add_argument("--family", help='the line the model belongs to, such as "GPT Sol"; kept from model.toml when left out')
    adding.add_argument("--released", help="the model's release date, YYYY-MM-DD; kept from model.toml when left out")
    adding.add_argument("--tier", type=int,
                        help="1 for the maker's flagship line, then 2, 3... for cheaper lines; the page lists low tiers first")
    linking = commands.add_parser("link", help="set or clear the video of a model that has one to itself, on the runs added with --timing")
    linking.add_argument("id")
    linking.add_argument("url", nargs="?")
    compiling = commands.add_parser("compile", help="join the videos of models whose pictures have no video yet, recording each picture's start")
    compiling.add_argument("videos", type=Path, help="folder holding auto-paint-<id>.mp4 for every model")
    compiling.add_argument("output", type=Path, help="the joined .mp4; a YouTube description is written beside it")
    compilation = commands.add_parser("link-compilation", help="set the joined video's URL on the pictures compile put in it")
    compilation.add_argument("url")
    options = parser.parse_args()
    try:
        if options.command == "build":
            build()
        elif options.command == "check":
            results, _ = collect()
            check_dropped()
            print(f"ok: {len(results['models'])} models, {sum(len(model['runs']) for model in results['models'])} runs")
        elif options.command == "review":
            review(options)
        elif options.command == "add":
            add(options)
        elif options.command == "link":
            link(options)
        elif options.command == "compile":
            compile_videos(options)
        else:
            link_compilation(options)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"site: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
