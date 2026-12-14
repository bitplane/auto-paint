# Adding runs to the results

The [results site](https://bitplane.github.io/auto-paint/) is built from `runs/`. Each model has a folder there, and each run is the folder Auto Paint wrote, copied in as it is. To add runs, put them in that folder and open a pull request. Runs for a model that's already on the site go next to the ones already there. A model can have any number of runs at each effort.

## Record

Use an Auto Paint release newer than 0.2.4, which writes `benchmark.json` with the time the run took and the versions it ran on. Run it from the model's folder, so the run lands where it belongs:

```sh
mkdir -p runs/claude-opus-4.8 && cd runs/claude-opus-4.8
auto-paint --harness claude --model claude-opus-4-8 --effort high
```

Leave out `--prompt`, `--reference` and `--output`, so the model picks its own subject. Each run makes an `auto-paint-<timestamp>` folder. Git ignores `drawing.mp4`, so you can commit the folder whole. Delete the folder of any run that failed or didn't draw anything.

## A new model

A model that isn't on the site needs a `model.toml` in its folder. Name the folder like the others: lower case, with dots and dashes, such as `gpt-6.3-astra`.

```toml
name = "GPT-6.3 Astra"
maker = "OpenAI"             # optional for the codex, claude, agy, grok and muse harnesses
family = "GPT Astra"         # optional: the line it belongs to
released = "2026-11-30"      # optional: when it came out
tier = 1                     # optional: 1 for the maker's flagship line, 2, 3... for cheaper ones

# Optional: per-million-token prices, to estimate what each run cost.
[pricing]
input_per_million = 8
cached_input_per_million = 0.40
output_per_million = 40
```

Runs through OpenRouter record what they were charged, so they need no prices. Set `cost_label = "OpenRouter cost"` for those. If the maker has a logo, add it to `site/logos/` and list it in `runs/makers.toml`.

## A video

This is optional, but people like watching the drawings. Upload the recording anywhere that links to a time, such as YouTube, and add a `run.toml` to the run's folder:

```toml
video = "https://youtu.be/VIDEO_ID"
seconds = 0   # where in the video the run starts
```

One video can hold several runs. Give each run the same `video` and its own `seconds`.

## Check it

From the checkout root:

```sh
python scripts/site.py check   # lists anything the build can't read
python scripts/site.py build   # makes site/results.json and site/images/
python -m http.server -d site  # look at http://localhost:8000
```

Commit only the folders under `runs/`. The pull request's checks list the runs it adds, with their pictures, and keep the built site as a download.
