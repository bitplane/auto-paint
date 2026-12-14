# Ranking the pictures

The "Best pictures" ranking on the [results page](https://bitplane.github.io/auto-paint/) comes from people
picking favourites, not from the models' ratings of their own work. Anyone can add theirs.

## Pick your favourites

You need Python 3 with numpy.

```sh
git clone https://github.com/bitplane/auto-paint
cd auto-paint
python3 scripts/rank.py serve
```

Open http://127.0.0.1:8766/ and give your name, in lower case. You'll see a grid of nine pictures. Click the
best, then the best of the rest, and so on; each one you pick leaves a gap. When one is left, or the rest
are bad (press Enter), a fresh grid comes. Number keys pick the picture with that number, and Backspace
takes back a pick.

If a picture is so bad you never want to see it again, press its "Bin it" button, or Shift and its number.
It leaves the grid, never comes back to you, and counts as worse than every picture in that grid you didn't
bin.

Judge the drawings as drawings: how good they are, and how well they show what they were meant to be. Which
model drew them is hidden.

Each grid you finish is one line in `ranking/answers/<your name>.jsonl`. Stop whenever you like; the next
time you start, you carry on. Add `?n=4` to the address for grids of four.

The status line shows how precisely your own answers place each picture so far. A few hundred picks gets a
decent ranking, and every grid after that sharpens it.

## Send them in

Open a pull request that adds your `ranking/answers/<your name>.jsonl`. Change only your own file. CI checks
that it's well formed, and when it's merged the site redeploys with everyone's answers ranked together.

`python3 scripts/rank.py show` prints the ranking from the answers you have, and `python3 scripts/rank.py
check` checks the files.

## How it works

Each pick is a choice of the best of the pictures left in the grid. A Plackett-Luce model fits a score to
every picture so that those choices are as likely as possible, with a prior that keeps a picture that has
never lost from running off to infinity. Each picture's range of places comes from scores drawn from the
fit's uncertainty: 5% of draws put it above its range and 5% below.

Your grids are chosen from your own answers only, so you bring your own opinion rather than being steered by
what other people already decided. The next grid starts with the two pictures whose order your answers are
least sure of, and adds the pictures with most to tell you about those. New pictures come first. The ranking
on the site fits everyone's answers together.

Pictures from a model that is later removed are ignored, so old answers never need changing.

## AI judges

AI models judge too, as an experiment, and their picks make a second ranking that the page can switch to.
They never mix with people's: their answers go in `ranking/judges/`, and `rank.py publish` fits them into
`site/ranking-models.json` on their own, every AI judge pooled.

```sh
python3 scripts/judge.py claude-opus-5.5 --model claude-opus-5-5 --grids 50
python3 scripts/judge.py gemini-4-hydrogen --harness gemini --price 1.5,0.075,7.5 --grids 50
```

A judge sees one image laid out like the ranking page: nine pictures, each captioned with its number and
what it was meant to be. It never sees which model drew them, nor any file name or address. It runs with no
tools from an empty folder, and answers with its picks, best first, and anything it bins.

Like a person, it carries on from its own answers, and is shown the grid they are least sure about, so
new pictures come up first. That is all a judge needs, new or old.

`--replay PERSON` gives it the grids a person answered instead. It was for checking that AI judges rank
anything like people do, and that check is done, so don't replay for a new judge or a new batch: a person's
grids are old pictures by the time a judge gets them. Replay only to answer a new question about a judge
against a person, then set the two side by side:

```sh
python3 scripts/rank.py compare gaz claude-opus-5.5 --models
```

This says how often they put two pictures in the same order, how often their best picks match, whether
the judge leans towards any maker's pictures where they disagree, and how alike the two whole rankings are.

A judge's file is named for its model and version, as the site names models (`claude-opus-5.5`,
`gpt-6.1-terra`), and every answer records the harness, model id, effort, layout and prompt version that
produced it, so answers given with different settings can be told apart later.
