"""Collect public job postings from the last 24 hours into a JSON array on stdout."""
from pathlib import Path
import logging
from time import perf_counter
from scout_log import event, elapsed
import argparse
import html
import re
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlsplit
from sources import check_stopped, fetch, source_key


def publication(value):
    """Keep date precision. Only actual times are converted to UTC timestamps."""
    if value is None or isinstance(value, str) and not value.strip():
        return None, "first_seen"
    value = value.strip()
    parsed = datetime.fromisoformat(value)
    if re.fullmatch(r"\d{4}-?\d{2}-?\d{2}", value):
        return parsed.date().isoformat(), "date"
    basis = "timestamp" if parsed.tzinfo else "assumed_utc"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds"), basis


def normalize(board, payload, seen, kind="ashby"):
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise ValueError("missing jobs array")
    for row in payload["jobs"]:
        if not isinstance(row, dict) or row.get("isListed") is not True:
            continue
        try:
            job = {key: row[key].strip() for key in
                   ("id", "title", "location", "jobUrl", "applyUrl")}
            if not all(job.values()):
                raise ValueError("empty field")
            if row.get("company"):
                job["company"] = row["company"]
            description = row.get("descriptionPlain") or row.get("description") or row.get("descriptionHtml")
            if isinstance(description, str) and description.strip():
                plain = re.sub(r"<[^>]+>", " ", html.unescape(description))
                job["description"] = " ".join(plain.split())
            for key in ("jobUrl", "applyUrl"):
                link = urlsplit(job[key])
                if link.scheme != "https" or not link.hostname:
                    raise ValueError("invalid link")
            published, basis = publication(row.get("publishedAt"))
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError) as error:
            event("posting.invalid", logging.WARNING, source=kind, error=type(error).__name__)
            continue
        yield dict(job, source=kind, board=board,
                   publishedAt=published, freshnessBasis=basis,
                   fetchedAt=seen)


def link_key(url):
    parts = urlsplit(url)
    query = tuple(sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                         if not k.lower().startswith("utm_") and k.lower() not in
                         {"gh_src", "ashby_jid_tracking", "gclid", "fbclid"}))
    return parts.netloc.lower(), parts.path.rstrip("/"), query, parts.fragment


def unique_jobs(jobs):
    seen = set()
    for job in sorted(jobs, key=lambda job: job["publishedAt"] or "", reverse=True):
        keys = {("id", job["source"], job["board"], job["id"]),
                ("url", link_key(job["jobUrl"])), ("url", link_key(job["applyUrl"]))}
        duplicate = bool(keys & seen)
        seen.update(keys)
        if not duplicate:
            yield job


def fresh_jobs(jobs, end, first_seen):
    end = end.astimezone(timezone.utc)
    start = end - timedelta(hours=24)
    for job in jobs:
        published = job["publishedAt"]
        if published is None:
            # Match by board and stable job ID even when the application URL changes.
            key = json.dumps([job["source"], job["board"], job["id"]], separators=(",", ":"))
            job["firstSeenAt"] = first_seen.setdefault(key, job["fetchedAt"])
            fresh = start <= datetime.fromisoformat(job["firstSeenAt"]) <= end
        elif job["freshnessBasis"] == "date":
            # Include either UTC calendar day intersecting the rolling window.
            fresh = start.date().isoformat() <= published <= end.date().isoformat()
        else:
            fresh = start <= datetime.fromisoformat(published) <= end
        if fresh:
            yield job


def collect(boards, *, now=None, first_seen=None):
    jobs = []
    failed = False
    visited = set()
    for position, board in enumerate(boards, 1):
        check_stopped()
        started = perf_counter()
        kind = "unknown"
        try:
            key = source_key(board)
            if key in visited:
                continue
            visited.add(key)
            kind, board = key
            before = len(jobs)
            payload = fetch(key)
            jobs.extend(normalize(board, payload, (now or datetime.now(timezone.utc)).isoformat(), kind))
            event("source.complete", index=position, source=kind, count=len(jobs)-before, duration_ms=elapsed(started))
        except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as error:
            event("source.failed", logging.WARNING, index=position, source=kind, error=type(error).__name__, duration_ms=elapsed(started))
            failed = True
    end = now if now is not None else datetime.now(timezone.utc)
    jobs = fresh_jobs(jobs, end, first_seen if first_seen is not None else {})
    return list(unique_jobs(jobs)), failed


def load_sources(path):
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() != ".json":
        return [line.strip() for line in text.splitlines()
                if line.strip() and not line.lstrip().startswith("#")]
    urls = json.loads(text)
    if not isinstance(urls, list) or not all(isinstance(u, str) and u.strip() for u in urls):
        raise ValueError("sources.json must contain an array of URL strings")
    return [u.strip() for u in urls]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boards", nargs="*", help="HTTPS career URLs or Ashby slugs")
    parser.add_argument("-f", "--file", type=Path, help="JSON URL array or text list")
    args = parser.parse_args()
    if args.file or not args.boards:
        try:
            args.boards.extend(load_sources(args.file or Path(__file__).with_name("sources.json")))
        except (OSError, ValueError) as error:
            parser.error(str(error))
    if not args.boards:
        parser.error("provide URLs or --file")
    jobs, failed = collect(args.boards)
    print(json.dumps(jobs, indent=2, ensure_ascii=False))
    sys.exit(int(failed))
