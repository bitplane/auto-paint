#!/usr/bin/env python3
"""Have an AI model rank the site's pictures the way a person does on the ranking page.

Each grid is drawn as one image laid out like the page, three by three, each
picture captioned with what it was meant to be and nothing else: no model
names, paths or URLs reach the judge. It answers with its picks, best first,
and any it bins, and the answer goes in ranking/judges/<judge>.jsonl with the
settings that produced it, so later runs with other settings can be told apart.

The judge carries on from its own answers: like a person, it is shown the
grid its own ranking so far is least sure about, so new pictures come first.
That is the way to run a judge, new or old.

    judge.py claude-opus-5.5 --model claude-opus-5-5 --grids 50

--replay PERSON gives it the grids a person answered instead, for `rank.py
compare` to set side by side. That check of AI judges against people is
done: don't replay for a new judge or a new batch, only for a new question.

Name a judge for its model and version, as the site names models where it can (claude-opus-5.5,
gpt-6.1-terra), so answers can be filtered by maker and family later; --model is the id the
harness wants, if that differs.

Three harnesses so far: claude (Claude Code's `claude -p`, stripped of its own
prompt, tools and MCP servers), codex (`codex exec`, read-only, no user
config) and gemini (the Gemini API, with the key in ~/.gemini-api-key). Codex
and Gemini report tokens but no cost: --price gives the per-million rates to
estimate one from.

    judge.py gpt-6.1-terra --harness codex --price 0.75,0.075,4.5 --grids 30
    judge.py gemini-4-hydrogen --harness gemini --price 1.5,0.075,7.5 --grids 50
"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import io
import json
from pathlib import Path
import random
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request

from PIL import Image, ImageDraw, ImageFont

import rank

PROMPT_VERSION = 1  # bump when PROMPT changes, so answers to different wordings can be told apart
PROMPT = """Which is the best drawing?

These {n} pictures were each drawn by an AI model in a Windows 98 style paint program, using \
the mouse and keyboard. Under each is what it was meant to be.

Judge them the way a person would on the ranking page: pick the best, then the best of the \
rest, and so on. You can stop whenever you think the rest are bad, and you can bin any \
picture you never want to see again (a binned picture counts as worse than every picture \
you didn't bin).

Reply with only a JSON object, no other text:
{{"picked": [numbers, best first], "binned": [numbers], "why": "one sentence on your top pick"}}"""
SYSTEM = "You judge drawings. Answer with the JSON object asked for and nothing else."
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def sheet(grid, subjects):
    """The grid as the ranking page shows it: three by three, half size, numbered captions underneath."""
    width, height, caption, gap = 360, 240, 22, 12
    try:
        font = ImageFont.truetype(FONT, 14)
    except OSError:
        font = ImageFont.load_default(14)
    rows = (len(grid) + 2) // 3
    board = Image.new("RGB", (3 * width + 2 * gap, rows * (height + caption) + (rows - 1) * gap), "#c0c0c0")
    draw = ImageDraw.Draw(board)
    for i, key in enumerate(grid):
        x, y = (i % 3) * (width + gap), (i // 3) * (height + caption + gap)
        board.paste(Image.open(rank.SITE / key).convert("RGB").reduce(2), (x, y))
        draw.text((x + 2, y + height + 3), f"{i + 1}. {subjects[key]}"[:44], fill="black", font=font)
    out = io.BytesIO()
    board.save(out, "PNG", optimize=True)
    return out.getvalue()


def ask_claude(picture, prompt, settings, workdir):
    """One fresh `claude -p` call with only the picture and the question. Returns (reply text, cost)."""
    message = {"type": "user", "message": {"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                     "data": base64.b64encode(picture).decode()}},
        {"type": "text", "text": prompt}]}}
    command = ["claude", "-p", "--model", settings["model"], "--input-format", "stream-json",
               "--output-format", "stream-json", "--verbose", "--max-turns", "1", "--tools", "",
               "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--system-prompt", SYSTEM]
    if settings.get("effort"):
        command += ["--effort", settings["effort"]]
    done = subprocess.run(command, input=json.dumps(message) + "\n", capture_output=True, text=True,
                          cwd=workdir, timeout=900)
    for line in reversed(done.stdout.splitlines()):
        event = json.loads(line) if line.startswith("{") else {}
        if event.get("type") == "result":
            return event.get("result", ""), event.get("total_cost_usd")
    raise RuntimeError(f"claude gave no result: {done.stderr[-400:]}")


def ask_codex(picture, prompt, settings, workdir):
    """One fresh `codex exec` call with the picture attached. Returns (reply text, estimated cost or None)."""
    image = Path(workdir) / f"grid-{threading.get_ident()}.png"
    image.write_bytes(picture)
    command = ["codex", "exec", "--model", settings["model"], "--ephemeral", "--skip-git-repo-check",
               "--sandbox", "read-only", "--ignore-user-config", "--ignore-rules", "-c", 'approval_policy="never"',
               "--json", "-i", str(image), "-"]
    if settings.get("effort"):
        command[2:2] = ["-c", f'model_reasoning_effort="{settings["effort"]}"']
    done = subprocess.run(command, input=prompt, capture_output=True, text=True, cwd=workdir, timeout=900)
    text, usage = None, None
    for line in done.stdout.splitlines():
        event = json.loads(line) if line.startswith("{") else {}
        if event.get("type") == "item.completed" and event["item"].get("type") == "agent_message":
            text = event["item"]["text"]
        if event.get("type") == "turn.completed":
            usage = event.get("usage")
    if text is None:
        raise RuntimeError(f"codex gave no answer: {done.stderr[-400:]}")
    cost = None
    if usage and settings.get("price"):
        fresh, cached, out = settings["price"]
        cost = ((usage["input_tokens"] - usage.get("cached_input_tokens", 0)) * fresh
                + usage.get("cached_input_tokens", 0) * cached + usage["output_tokens"] * out) / 1e6
    return text, cost


def ask_gemini(picture, prompt, settings, workdir):
    """One Gemini API call with the picture inline; the key is read from ~/.gemini-api-key.
    Returns (reply text, estimated cost or None): thinking tokens are billed as output."""
    key = (Path.home() / ".gemini-api-key").read_text().strip()
    config = {"responseMimeType": "application/json"}
    if settings.get("effort"):
        config["thinkingConfig"] = {"thinkingLevel": settings["effort"]}
    body = {"systemInstruction": {"parts": [{"text": SYSTEM}]}, "generationConfig": config,
            "contents": [{"role": "user", "parts": [
                {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(picture).decode()}},
                {"text": prompt}]}]}
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{settings['model']}:generateContent",
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        reply = json.load(urllib.request.urlopen(request, timeout=300))
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"gemini HTTP {error.code}: {error.read().decode()[:400]}") from None
    parts = reply["candidates"][0]["content"]["parts"]
    text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
    usage, cost = reply.get("usageMetadata", {}), None
    if settings.get("price"):
        fresh, cached, out = settings["price"]
        hits = usage.get("cachedContentTokenCount", 0)
        cost = ((usage.get("promptTokenCount", 0) - hits) * fresh + hits * cached
                + (usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)) * out) / 1e6
    return text, cost


HARNESSES = {"claude": ask_claude, "codex": ask_codex, "gemini": ask_gemini}


def judge_grid(grid, subjects, settings, workdir):
    """Ask about one grid; returns the answer line, or raises."""
    grid = list(grid)
    random.shuffle(grid)  # the order a person saw it in says nothing
    text, cost = HARNESSES[settings["harness"]](sheet(grid, subjects), PROMPT.format(n=len(grid)), settings, workdir)
    reply = json.loads(text[text.index("{"):text.rindex("}") + 1])
    picked = [grid[n - 1] for n in reply.get("picked", []) if 1 <= n <= len(grid)]
    picked = list(dict.fromkeys(picked))
    binned = [grid[n - 1] for n in reply.get("binned", []) if 1 <= n <= len(grid) and grid[n - 1] not in picked]
    if problem := rank.answer_problem(grid, picked, list(dict.fromkeys(binned))):
        raise ValueError(problem)
    return {"shown": grid, "picked": picked, **({"binned": binned} if binned else {}), "why": reply.get("why"),
            "judge": settings, "cost_usd": cost, "time": datetime.now(UTC).isoformat(timespec="seconds")}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("name", help="the judge's file name: the model and its version, such as claude-opus-5.5")
    parser.add_argument("--model", help="the id the harness is given; defaults to the name")
    parser.add_argument("--harness", default="claude", choices=sorted(HARNESSES))
    parser.add_argument("--effort", help="reasoning effort, if the model takes one")
    parser.add_argument("--price", help="dollars per million fresh input, cached input and output tokens, "
                        "such as 0.75,0.075,4.5, to estimate costs a harness doesn't report")
    parser.add_argument("--grids", type=int, help="how many grids to judge (default 20, or all of a replay)")
    parser.add_argument("--replay", metavar="PERSON", help="judge the grids this person answered instead, to compare the two; not for new judges")
    parser.add_argument("--jobs", type=int, default=4, help="grids at once when replaying (default 4)")
    options = parser.parse_args()

    out = rank.JUDGES / f"{options.name}.jsonl"
    if not rank.JUDGE.match(options.name):
        raise SystemExit("a judge's name is lower-case letters, digits, dots and dashes")
    price = [float(rate) for rate in options.price.split(",")] if options.price else None
    settings = {"harness": options.harness, "model": options.model or options.name,
                **({"price": price} if price else {}),
                **({"effort": options.effort} if options.effort else {}), "layout": "grid", "prompt": PROMPT_VERSION}
    found = rank.pictures()
    subjects = {key: picture["subject"] or "?" for key, picture in found.items()}
    lock = threading.Lock()
    out.parent.mkdir(parents=True, exist_ok=True)

    def mine():
        return rank.read_answers(rank.JUDGES).get(options.name, [])

    def save(line):
        with lock, out.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(line) + "\n")
        print(f"picked {len(line['picked'])}, binned {len(line.get('binned', []))}, "
              f"${line['cost_usd'] or 0:.3f}: {line['why']}", flush=True)

    with tempfile.TemporaryDirectory() as workdir:  # no project files for the judge to find
        if options.replay:
            done = {tuple(sorted(answer["shown"])) for answer in mine()}
            grids = [answer["shown"] for answer in rank.judge_answers(options.replay)
                     if all(key in found for key in answer["shown"]) and tuple(sorted(answer["shown"])) not in done]
            print(f"{len(grids)} of {options.replay}'s grids still to judge", flush=True)

            def one(grid):
                for attempt in (1, 2):
                    try:
                        return save(judge_grid(grid, subjects, settings, workdir))
                    except Exception as error:
                        print(f"attempt {attempt} failed: {error}", flush=True)

            with ThreadPoolExecutor(options.jobs) as pool:
                list(pool.map(one, grids[:options.grids]))
            return

        # Carry on from its own answers, one grid at a time: each answer changes which grid is most useful next.
        failures = 0
        for _ in range(options.grids or 20):
            answers = mine()
            keys = sorted(set(found) - rank.binned_by(answers))
            grid = rank.state(keys, answers)["next"]
            try:
                save(judge_grid(grid, subjects, settings, workdir))
            except Exception as error:
                failures += 1
                print(f"failed: {error}", flush=True)
                if failures >= 3:
                    raise SystemExit("three failures; stopping")


if __name__ == "__main__":
    main()
