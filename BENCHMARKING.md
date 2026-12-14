# Benchmarking a model

The results site lives in `site/`. It is a static page that reads `site/results.json` and the PNGs in `site/images/`. `python scripts/site.py build` makes both from the runs in `runs/`, and they are never committed. Pushing a change under `runs/` or `site/` to master builds and deploys it through `.github/workflows/pages.yml`. Recordings stay out of git. `/auto-paint*` is ignored, so keep your working run folders under `auto-paint/` in the checkout.

Each model gets one run per effort it offers, up to five: low, medium, high, xhigh, max. Leave out `--prompt`, `--reference` and `--output` so the model picks its own subject.

## 1. Record

Check the harness CLI is installed and knows the model first. A Codex client that is too old rejects new GPT models, for example. Then record each effort from a folder of its own. The five runs can go at the same time.

```sh
mkdir -p auto-paint/gpt/astra-6.3 && cd auto-paint/gpt/astra-6.3
for effort in low medium high xhigh max; do
  python ../../../scripts/demo_video.py record --from-source -- \
    --harness codex --model gpt-6.3-astra --effort $effort --no-watch > $effort.log 2>&1 &
done
wait
```

Each run makes an `auto-paint-<timestamp>` folder holding `drawing.png`, `drawing.mp4`, `evaluation.json`, `usage.json` and `benchmark.json`. If a run fails or has no `evaluation.json`, move it into a `failed/` folder beside the others so it can't reach the manifest. Retry an effort once when the provider caused the failure, such as a content filter misfiring or a rate limit. When the model caused it, it gets no result.

### Models only on OpenRouter

Run these through the `opencode` harness with `--model openrouter/<provider>/<model>`. OpenCode reads the key from `OPENROUTER_API_KEY`, and `opencode models --verbose` shows which efforts (its `variants`) a model has. Check a model takes images and calls tools before spending on it. Run one effort at a time: free models have tight rate limits, and a paid run costs well under a dollar. OpenCode records what OpenRouter charged for the drawing in `usage.json`, so the manifest needs no prices. Give each run `cost_label = "OpenRouter cost"`.

## 2. Write the manifest

Put `demo.toml` next to the run folders, with runs in effort order. Every run needs the same `title`, because the site makes one entry per title. Copy the per-million-token prices from the provider's pricing page.

```toml
title = "GPT-6.3 Astra Paintrs demo"
date = "December 2026"
speed = 8

[[runs]]
directory = "auto-paint-1797022437797"
title = "GPT-6.3 Astra"
effort = "low"

[runs.pricing]
input_per_million = 8
cached_input_per_million = 0.40
output_per_million = 40

# ...then one [[runs]] block for each other effort.
```

`scripts/demo/README.md` lists the other manifest fields.

## 3. Build the video

```sh
python ../../../scripts/demo_video.py build demo.toml auto-paint-gpt-6.3-astra.mp4
```

This also writes `auto-paint-gpt-6.3-astra.timing.json`, which says where each run starts. Watch a few seconds of each run, then upload it to YouTube by hand. No script does that step.

## 4. Update the site

From the checkout root:

```sh
python scripts/site.py add auto-paint/gpt/astra-6.3/demo.toml --tier 1 \
  --timing auto-paint/gpt/astra-6.3/auto-paint-gpt-6.3-astra.timing.json
python -m http.server -d site    # look at http://localhost:8000
```

`add` copies each run's drawing and JSON files into `runs/<id>/<run folder>/`, writes `runs/<id>/model.toml`, and builds the site. Anything the manifest says about a run that its files don't, such as `pricing` or `review = false`, goes in a `run.toml` beside them, or in `model.toml` when every run shares it. Runs already in `runs/<id>/` stay. The id is the title as a slug, such as `gpt-6.3-astra`. The maker comes from the harness. For `opencode` runs, put `maker = "..."` in the manifest or pass `--maker`.

`--tier` places the model within its maker. Use 1 for the flagship line and higher numbers for cheaper lines. The page lists tiers in order, newest version first within a tier. The current tiers are: Astra 1, Sol 2, Terra 3, Luna 4; Fable 1, Opus 2, Sonnet 3, Haiku 4; Grok 1; Wonder 1, Spark 2, Ember 3; Gemini Argon and Carbon 1, Neon 2, Hydrogen 3; Qwen Max 1; Kimi 1; MiniMax 1. Re-adding a model keeps its tier.

A run that fails, or finishes without drawing anything, gets no result. Leave it out of the manifest, and don't change a harness to rescue a model that can't follow the instructions. Deleting `runs/<id>/` takes a model off the site, and deleting one run folder takes off that picture.

Don't rank or describe models by their score. Each model rates its own picture, and the rating only sets the tone of its closing line.

A picture on the site links to the second its run starts in a video, when its `run.toml` gives one as `video` and `seconds`. Videos go up in batches, joined into one upload, rather than one upload per model. Put each new model's video in one folder, then join the ones with pictures that have no video yet:

```sh
python scripts/site.py compile ~/Downloads/auto-paint-videos ~/Downloads/auto-paint-videos/batch-2.mp4
```

`compile` joins them in page order without re-encoding and records the second each picture starts. It only takes runs added with `--timing` that have no video, so a model's video must hold just those runs. Contributed runs bring their own video or go without. It writes `batch-2.txt` beside the video: a title and a description with a chapter per model. Upload the video with that text, then give the URL to the pictures in it:

```sh
python scripts/site.py link-compilation https://youtu.be/VIDEO_ID
```

Pictures already on YouTube keep their links, even when their model is re-added. A model with a video to itself takes `python scripts/site.py link <id> <url>` instead, which sets it on the model's runs added with `--timing`. Until a picture has a URL, the page shows no video link for it. Uploads longer than 15 minutes need a phone-verified YouTube account.

Commit `runs/<id>/` and nothing else from the run. `python scripts/site.py check` lists anything in `runs/` that the build can't read.
