# Job tracker

## Default collection

Edit [sources.json](../sources.json) to add or remove trusted HTTPS URLs. Keep
one JSON array of quoted URLs separated by commas. Run from this directory

```sh
python3 collect.py > latest.json
```

With no arguments, the script loads sources.json next to collect.py.
Explicit URLs or --file replace the defaults. For a separate shortlist use
`python3 collect.py --file shortlist.json`. A sample shortlist follows.

```json
[
  "https://jobs.akamai.com/en/sites/CX_1",
  "https://jobs.ashbyhq.com/linear",
  "https://job-boards.greenhouse.io/stripe"
]
```

Akamai uses its public Oracle career site and reads ExternalPostedStartDate
from job details. Remote OK, Jobicy and Arbeitnow use the exact feed URLs in
sources.json. Only the latest batch returned by each of those three feeds is
read. Arbeitnow uses the board's creation timestamp. Board dates can differ
from the original employer's posting date. These sources link to the listing.
Keep source attribution and listing links when displaying results.

## Collect public jobs

Use Python 3.11+ and curl. From the project directory run

```sh
python3 collect.py linear > jobs.json
```

For a careers page at `https://jobs.ashbyhq.com/linear`, the board name is
`linear`. Pass multiple board names separated by spaces to combine their feeds.

The collector downloads the board feed and keeps only listings published
within the 24 hours ending when collection finishes, including both endpoints.
It uses the board’s time zone-aware `publishedAt` and skips future dates or
missing publication times. Run again to refresh the window.

Each run produces a fresh JSON snapshot sorted by the board's publication time
(newest first). Use `jobUrl` to read a listing and `applyUrl` to apply.
`fetchedAt` records this fetch only. No history is stored.
Only public listed jobs with usable dates and both HTTPS links are included.

Warnings go to stderr. A failed board returns exit status 1 and the output
still contains results from successful boards. Redirecting to the same file
replaces the previous snapshot even on failure.

Run offline tests with `python3 -m unittest test_collect`.

## Optional text file

Copy and edit the sample file, then run

```sh
cp sources.example.txt sources.txt
python3 collect.py --file sources.txt > latest.json
```

Use one trusted HTTPS URL per line. Blank lines and lines starting with # are
ignored. You can also pass multiple quoted URLs directly on the command line.

Ashby and Greenhouse board root URLs fetch the full board, ignoring page filters.
Greenhouse uses first_published. Other pages must embed JSON-LD JobPosting
entries with url and a timezone-aware datePosted. JavaScript rendering, pagination
and following links to detail pages are unsupported. For Greenhouse and JSON-LD,
applyUrl points to the listing where you can look for the application form.

Within each run, repeated boards are fetched once. Matching board-specific IDs
or shared listing/application URLs keep the newest record. Common tracking
parameters are ignored. Separate URLs without shared IDs can remain distinct.

## Ask local Qwen about jobs

Install dependencies with `.venv/bin/python -m pip install -r requirements-agent.txt`
after creating the environment with `python3 -m venv .venv`. Set these values
in the project’s `.env` using your local generation server.

```dotenv
MODEL_URL=http://127.0.0.1:8000/generate
API_KEY=replace-with-your-key
MODEL_NAME=Qwen/Qwen3.5-4B
```

The ADK router, job search and scoring share the same HTTP adapter. A bare
server URL gets /generate appended. The adapter sends a POST with
`{"prompt":"..."}` and `X-API-Key: <API_KEY>` for all model calls.
Use the raw key as API_KEY without a Bearer prefix. The server selects the deployed model.
MODEL_NAME labels it in ADK. Responses can be plain text or JSON with a
response, generated_text, text, output or result field.

Run `.venv/bin/python job_agent.py "Find analyst jobs in Nuremberg"`.
Qwen extracts keywords. Python calls the collector directly, so native tool
calling is optional. With MODEL_URL or API_KEY unset, basic keyword matching
still works. Press Enter at the prompt for all jobs. Scout and the CLI reuse jobs.json for 24 hours after it is written.
Each query filters the complete saved list and previews up to ten matches.
Reading the snapshot does not extend its lifetime. Its file modification time
records the last fetch, so manually editing it also resets the timer.
Missing, invalid or expired snapshots trigger a new collection. An explicit
collect.py run or personalized_agent.py --live still requests fresh data.

Run tests with `.venv/bin/python -m unittest`.

## Personalized job agent

Install the updated requirements-agent.txt as above. Keep your résumé outside
the project or in the ignored private/ directory. Run the agent interactively
with `.venv/bin/python personalized_agent.py` or pass preferences directly.

```sh
.venv/bin/python personalized_agent.py --resume ~/Documents/resume.pdf \
  --roles "software engineer,backend developer" --locations "London,Remote" \
  --skills "Python,Go" --exclude "intern,staff" --limit 5
```

Use a text-based PDF, DOCX, TXT or Markdown file. Check MODEL_URL before
running. Each request sends your résumé, preferences and one listing to that
generation endpoint. MODEL_NAME defaults
to Qwen/Qwen3.5-4B. There is no keyword fallback for personalized ranking.

Add `--live` to collect the last 24 hours with descriptions when available.
Older jobs.json snapshots may lack descriptions. The model then receives
only listing metadata. Each job gets a separate request. RANKING_WORKERS controls the number of concurrent
requests in Scout. MODEL_BATCH_SIZE controls the maximum compatible requests in
one Qwen generation pass. Both default to 2 and accept 1–32. Start small because
longer prompts increase memory use for the entire padded batch. Uvicorn uses
one process to keep one copy of the weights. Set both values to 1 for serial
processing. Stopping a ranking cancels all active requests and skips pending jobs.
For 364 listings, even `--limit 5` evaluates all 364. The agent includes the JSON
schema in the prompt, validates responses with Pydantic and retries once on
invalid output.

### Assessment output

The CLI prints assessments. Scout keeps matches in memory only for
the current page session. No assessment report is written to disk.

Qwen evaluates eight criteria on a 0–5 scale. A JSON null means insufficient
listing information. Python recomputes the weighted mean over applicable
criteria, scales it to 100, rounds it and assigns the recommendation band.
See scoring.py for weights and thresholds. Missing descriptions force low
confidence. Zero scores and confirmed mandatory conflicts are excluded from the shortlist. UNKNOWN never disqualifies a job.

## Interactive supervisor

Run `.venv/bin/python supervisor.py` after configuring the model above.
Qwen routes natural-language requests. Each agent keeps its own ADK session
until the CLI exits. The ranking model sees the last three ranking requests.
The CLI keeps preferences and résumé text in memory until exit.
Use /profile to replace the preferences and /forget to clear the profile
and session histories. Neither command removes jobs.json or your résumé.

1. Ask “Fetch jobs”. When the cache expires, Scout replaces jobs.json with the entire fresh
   collection and displays up to ten matches. Search terms affect the preview
   only. Partial results are saved with a warning. A failed fetch with no
   results preserves the previous file.
2. Ask “Show saved jobs” to preview the snapshot without refreshing it.
3. Ask “Personalize the jobs”. Enter a résumé path and comma-separated
   roles such as `AI Engineer, Backend Developer`. Locations, skills and
   exclusions are optional. Qwen scores every saved listing against your
   profile and the best fitting role. The top ten positive scores appear
   in the terminal. Ranking leaves jobs.json unchanged.
4. Type `exit` to quit. The saved listings remain available across sessions.

## Scout web chat

Run `.venv/bin/python ui.py` and open http://127.0.0.1:8765 in your browser.
This single-user app binds to loopback. Keep it running while you chat.
The three welcome shortcuts run the corresponding actions directly.
Free-text requests use the Qwen supervisor. Fetch and ranking requests
return brief confirmations in chat. Open Personalized jobs to search the
latest eligible matches, expand their score breakdowns and follow application
links. Only fetched listings persist in jobs.json. Chats in one browser page
share that page's profile and results. Reloading or opening a new page starts
a fresh session. The browser requests cleanup on page exit. Inactive server
sessions are reclaimed on later requests after an hour of inactivity.
Only one search or ranking runs at a time. Ranking sends the extracted
résumé text to the configured local model for each listing.

## Local Qwen API

The local server checks the tokenized chat template plus requested output
against the loaded model's max_position_embeddings (262,144 for the installed
Qwen3.5-4B). Scout requests 1,024 output tokens for scoring and 256 for other
calls with thinking disabled. Large requests may exceed available memory or
take longer than the client timeout. The server exposes context_tokens in
the authenticated health response.

## Timing and backend logs

Each chat reply shows the elapsed time from sending the message to receiving
the response. Hover over it for backend processing time and the request ID.
The live timer runs until the request finishes. The backend sends timing and
correlation information in Server-Timing and X-Request-ID headers.

Scout writes JSON logs to stderr only. Use the request ID to follow an
operation through routing, collection, model calls and ranking. Times are
in milliseconds. Logs omit prompts, response bodies, résumé text and keys.

During ranking the chat displays finished, active and failed counts.
Scout prints ranking.waiting and Qwen prints batch.waiting every 15 seconds
while busy. These indicate elapsed time, not token throughput. Check the two
terminals that launched the services. No log files are created. If a batch
hits the five-minute model timeout, try MODEL_BATCH_SIZE=1 in the hosting
terminal and RANKING_WORKERS=1 in the Scout terminal before restarting.
