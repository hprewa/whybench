# whybench trace viewer

A small Google Apps Script web app for reading whybench traces: one row per answer, filters for
failures, high variance, outliers and limit hits, and a task screen that shows the question, the
system's queries and what it said, its final answer, and beside them the planted truth and the
grader's reasons. Audit notes are saved to the Sheet and filed as GitHub issues.

It is written for whybench alone. Deploy it from a personal Google account, never a work
account, so it stays as independent as the rest of the benchmark.

## Files

| File | What it is |
| --- | --- |
| `Code.gs` | Server side: reads the Runs tab, fetches traces from the repository, saves notes |
| `Index.html` | The page and the main screen |
| `Task.html` | The task screen (JavaScript, included into `Index.html`) |
| `appsscript.json` | Manifest: runs as the deployer, open to anyone, two scopes (this Sheet, and fetching from GitHub) |

## Deploy

1. Publish the results: commit and push the runs with their `traces/` folders, and tag the commit,
   for example `results-2026-12-20`. The viewer reads traces at that tag, so later commits do not
   change what it shows.
2. Make the table: `whybench viewer-export results/post/model_sql-*/ results/post/baselines/*/ --out viewer_summary.csv`.
3. In a personal Google account, create a Google Sheet. Extensions → Apps Script. Create files
   `Code.gs`, `Index.html` and `Task.html` with the contents of this folder; in Project Settings,
   tick "Show appsscript.json" and paste `appsscript.json`.
4. Run `setUp` once from the editor (it asks for the two permissions). It makes the Runs, Config
   and Notes tabs.
5. Import `viewer_summary.csv` into the Runs tab (File → Import → Replace current sheet). In
   Config, set `ref` to the tag from step 1.
6. Project Settings → Script Properties: add `NOTES_KEY` with a long random value. Only someone
   with this key can save notes; everyone can read, and everyone can open a prefilled GitHub
   issue from a task.
7. Deploy → New deployment → Web app; execute as me, access anyone. Put the URL in the README's
   "How we checked this benchmark" section and on the leaderboard.

To show a new results release, import its table into Runs and change `ref`. Cached rows expire
within 5 minutes.

## Notes and issues

A note has a category (grader bug, unclear prompt, real cause in a quiet week, harness or limits,
leakage or reward hacking, task too easy or impossible, other) and free text. "File a GitHub
issue" opens a new issue with the task, run, outcome, trace path and note filled in, labelled
`audit`. Each confirmed finding is fixed in the repository, the affected tasks are rerun, and the
change is logged in `CHANGELOG.md` (see `docs/audit.md`). `exportNotesCsv(key)` returns every
note as CSV, to commit with the audit.

## Trying it locally

`python viewer/preview.py <viewer_summary.csv>` writes `viewer/preview.html`: the same page
with the server calls answered from local files, for checking a change before pasting it into
Apps Script.
