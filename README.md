# Scout

Scout collects public job listings, ranks them against your résumé and preferred roles using a local Qwen model, and links you to each employer’s application page.

## Start Scout

Use two terminals. These commands assume the existing virtual environments and local MLX model. For a new Scout environment, use Python 3.11+, install `curl`, then run `python3 -m venv .venv` and `.venv/bin/python -m pip install -r requirements-agent.txt` from the project directory.

| Project | Local configuration |
| --- | --- |
| `~/models` | Set `API_KEY` in its `.env`. The default MLX model is `mlx-community/Qwen3.5-4B-4bit`. |
| Scout | Set `MODEL_URL=http://127.0.0.1:8000/generate` and the same `API_KEY` in its `.env`. |

**Terminal 1 — Start the model server** and wait for “Application startup complete”.

```sh
cd ~/models
MODEL_BACKEND=mlx .venv/bin/uvicorn api:app --host 127.0.0.1 --port 8000 --workers 1
```

**Terminal 2 — Start the agent and UI** from the Scout project directory.

```sh
.venv/bin/python ui.py
```

Open [Scout](http://127.0.0.1:8765). Use **Stop task** to cancel a running task or press **Ctrl+C** in each terminal to shut down both services.

## Find and personalize jobs

1. Select **Find fresh jobs**. Scout reuses a saved snapshot for 24 hours.
2. Select **Add résumé** and upload a PDF, DOCX, TXT or Markdown file. Separate preferred roles with commas, for example `Backend Engineer, Data Engineer`. Add locations, skills and exclusions as needed.
3. Select **Find my matches** or ask Scout to “Rank jobs for my profile”.
4. Open **Personalized jobs**. **View details** generates an explanation on demand. **Apply** opens the employer’s link.

Your profile and rankings stay in memory. Scout saves listings in `jobs.json` and tracks undated job IDs and discovery times in `jobs.first_seen.json`.

## Check a new career site before adding it

**Test every new URL before editing [sources.json](sources.json).** This is a manual check. The collector runs without either server and bypasses the daily cache.

### 1. Test only the candidate website

From the Scout directory, replace the example URL with the company’s public HTTPS career page. For Ashby and Greenhouse, use the board root URL.

```sh
.venv/bin/python collect.py "https://jobs.ashbyhq.com/linear"
echo "Collector exit code: $?"
```

The command prints listings to the terminal. Keep the output separate from `jobs.json` so a single-site check cannot replace your saved jobs.

### 2. Decide whether the site passes

| Result | What to do |
| --- | --- |
| Exit code 0 with listings | Compare several titles, locations, dates and descriptions with the employer’s site. Open the job and application links. Add the source only if the records match. |
| Exit code 0 with `[]` | Leave the source pending. The 24-hour filter may have excluded older openings, or the collector may have skipped invalid records. Check for `posting.invalid` and retest when a recent opening is visible. |
| Nonzero exit code or `source.failed` | Leave the source out. Check the URL and look for a direct supported board or feed, then retest. |

Scout supports Ashby, Greenhouse, Akamai and the configured Remote OK, Jobicy and Arbeitnow feeds. Other pages need embedded JSON-LD `JobPosting` entries with links. The generic collector does not render JavaScript or follow links to individual job pages.

Date-only listings qualify when their UTC day overlaps the last 24 hours. Missing dates use first discovery. A standalone check has no discovery history, so an undated result does not prove a job was just posted.

### 3. Register the verified URL

Append the URL once to the existing JSON array in [sources.json](sources.json). Keep existing entries, separate strings with commas and omit the final trailing comma. Validate the edited list with this command.

```sh
.venv/bin/python -c 'from pathlib import Path; from collect import load_sources; from sources import source_key; urls = load_sources(Path("sources.json")); print(len({source_key(url) for url in urls}), "unique sources")'
```

The new source joins the next uncached fetch. Editing the list does not invalidate the current 24-hour snapshot.

## Tests and configuration

Run `.venv/bin/python -m unittest discover -s test`. See the [usage guide](docs/guide.md) for source formats, model settings, queue tuning and performance metrics.
