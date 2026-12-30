# Job tracker

## Default collection

Follow the [new source check](../README.md#check-a-new-career-site-before-adding-it) before adding any URL to [sources.json](../sources.json). Keep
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
python3 collect.py linear
```

For a careers page at `https://jobs.ashbyhq.com/linear`, the board name is
`linear`. Pass multiple board names separated by spaces to combine their feeds.

Scout uses a rolling 24-hour window including both endpoints. The
`freshnessBasis` field describes how each listing qualified.

- `timestamp` uses the publisher's timestamp converted to UTC.
- `assumed_utc` treats a timestamp without a timezone as UTC.
- `date` keeps the original calendar date when its UTC day overlaps the
  window. This can include jobs older than 24 hours.
- `first_seen` leaves `publishedAt` null and uses `firstSeenAt` for missing
  or blank dates. On first discovery these jobs may already be old.

Saved fetches keep undated listing identities and first discovery times in
`jobs.first_seen.json` beside `jobs.json`. Deleting the index resets that
history. Standalone collect.py and unsaved live searches have no persistent
history. Malformed nonempty dates are skipped. Akamai uses the listing
date when the exact detail timestamp is absent.

Dated jobs appear first, newest first. `fetchedAt` records the current fetch.
Only public listed jobs with both HTTPS links are included.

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
entries with url. The datePosted field is optional. JavaScript rendering, pagination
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
running. The first ranking with listings sends the résumé to Qwen once.
Scout validates a compact profile containing skills, experience, projects,
education and certifications, then drops the raw text from the agent.
All ranking workers reuse that profile. Each listing is evaluated with
the current preferences separately. Replacing a résumé invalidates the
profile. Changing preferences in the UI keeps it. If extraction fails,
ranking stops and you can retry without re-uploading. The console event
resume.extraction.complete reports character counts only. MODEL_NAME defaults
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

### Scout ranking queue

Each run uses a bounded in-memory queue of job indexes. Workers share the
extracted profile and HTTP client. Stop cancels the producer, workers and retries.
Progress counts failed listings as completed. The agent keeps failed IDs,
indexes, attempt counts and reasons in `dead_letters` until the next ranking,
profile reset or session end. There is no disk recovery.

| Scout setting | Default | Purpose |
| --- | ---: | --- |
| RANKING_WORKERS | 2 | Concurrent consumers |
| RANKING_QUEUE_SIZE | 20 | Waiting jobs before the producer pauses |
| RANKING_MAX_RETRIES | 1 | Extra attempts for transient errors, 0 disables |
| RANKING_RETRY_DELAY | 2 | Initial seconds of exponential backoff, capped at 60 |
| RANKING_TIMEOUT | 300 | Seconds per scoring attempt including JSON correction |

The HTTP client also has a 300-second read timeout. Invalid model output gets
one correction request. Authentication, missing endpoints and connection
failures stop the run. A rejected listing (400 or 422) is skipped individually.

### Prompt caching

Start both updated services to enable caching. During ranking, Qwen3.5 reuses
up to 4,096 matching tokens of instructions and candidate data in memory.
Each request still sends the full prompt and gets a fresh score. Scoring omits empty fields
and skips the board name when a company is available. Scoring removes adjacent
duplicate sentences and recognizable boilerplate such as social links and
generic privacy notices. Saved jobs and explanations retain the original text.
Look for `prefix.miss` then `prefix.hit` in the model logs. The host keeps one
entry. Scout requests cleanup on completion or cancellation, and the host
also clears it after five idle minutes. Set `PROMPT_CACHE=0` in Scout to disable.

### Assessment output

The CLI prints compact scores. No explanations are generated during ranking.
Use **View details** in Personalized jobs or ask “Explain match #2” in chat
or the interactive CLI. Match numbers refer to the latest full ranking even
when filtering. Qwen receives the original score, listing and candidate profile.
The response adds a reason, strengths, skill gaps and mandatory requirements
without modifying the score. Successful explanations are reused until the next
ranking, profile update or end of session.

Scout keeps matches in memory only for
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
The CLI keeps the extracted profile and preferences in memory until exit.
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
links. Only fetched listings and undated job discovery metadata persist. Chats in one browser page
share that page's profile and results. Reloading or opening a new page starts
a fresh session. The browser requests cleanup on page exit. Inactive server
sessions are reclaimed on later requests after an hour of inactivity.
Only one search or ranking runs at a time. Only the structured summary, preferences, recent ranking requests and
listing are included in each scoring call.

## Local Qwen API

The local server checks the tokenized chat template plus requested output
against the loaded model's max_position_embeddings (262,144 for the installed
Qwen3.5-4B). Scout requests 512 output tokens for extraction, 768 for explanations, and 256 for scoring and other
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

### Model performance logs

Restart the model service to enable the metrics. Match `batch.queue` and
`batch.complete` by `id` with `inference.metrics` by `batch_id` in the model
terminal. Lists follow request order. No prompt or generated text is logged.

- `queue_ms` measures time before dispatch, including batch collection.
  `total_ms` includes waiting and server processing, excluding network transit.
- `setup_ms` covers prompt formatting and tokenization. `prefill_ms` includes
  cache preparation through first token selection. `first_token_ms` includes setup.
- `decode_ms` covers subsequent tokens and generation finalization.
  `generation_ms` includes setup and text conversion. Rates in `prefill_tokens_s`
  and `decode_tokens_s` are aggregate batch rates. Decode excludes the first
  token per row and is null for single-token outputs.
- `input_tokens` excludes padding. `cached_tokens` counts avoided prefix work
  across rows, including shared work within a cold batch. `output_lengths`
  includes EOS and excludes padding after EOS.
- `process_peak_rss_mib` is the process lifetime high-water mark.
  `mps_allocated_mib` and `mps_driver_mib` are end-of-generation snapshots
  of tensor and driver memory. These measurements overlap. Do not sum them.

MPS synchronization at timing boundaries adds some overhead. Failed batches
log elapsed time and error type. Complete phase metrics require successful generation.

### Compare MLX-LM and Transformers offline

Stop the local model server first to free GPU memory. From Scout run
`.venv/bin/python benchmark.py --jobs 3`. Increase to `--jobs 30` for a larger
sample. Use `--engine mlx` or `--engine torch` to run one engine.
The benchmark uses the Python environment under `~/models` and expects one
complete local snapshot each of Qwen3.5-4B and mlx-community/Qwen3.5-4B-4bit.

Each engine runs in its own process, sequentially, with one short warm-up.
Both use the same synthetic profile, scoring prompt, and listings sampled by
description length. The default limit is 256 output tokens. No retries,
batching or cross-job prefix reuse. No server calls or result files.

Compare valid scores per minute first. The time ratio includes invalid attempts
and excludes loading and warm-up. A ratio above 1 means MLX finished sooner.
Score differences reflect both the backend and quantization (MLX affine vs
bitsandbytes NF4). They do not establish which scores are more accurate.
Active memory samples are backend-specific. Peak RSS covers each process lifetime.

### Length-based batching

With multiple workers Scout submits shorter descriptions first. Original
indexes still determine ties and failed-job records. With MODEL_BATCH_SIZE
above one the server considers up to four batches of waiting requests
(64 maximum). When a compatible group exceeds one batch, it counts tokens
after applying the chat template and groups similar lengths. The batch
containing the oldest request runs first. The window drains before more
requests are admitted for scheduling. Inspect input_lengths and padding_tokens
in inference.metrics. Length counting adds tokenizer work when reordering.

### Structured responses

The MLX server uses `llguidance==1.11.0` in the model environment to constrain
each row with the optional `response_schema` sent to `/generate`. Install it
when rebuilding that environment. Routing remains free text. PyTorch uses
client validation only. Restart both services after updating.

Scout validates one JSON object per response, allowing an enclosing Markdown
fence. It checks types, ranges, exact preferred roles and nonempty résumé
evidence. A failed check gets one corrective retry per scoring attempt.
Truncated résumé and score retries double the output budget. Explanations
retry with a shorter 384-token format limited to one entry per list. Look for `model.finish` and `json.invalid` in Scout.
Only schema-defined field names and diagnostic metadata are logged.
