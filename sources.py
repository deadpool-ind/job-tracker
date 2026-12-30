"""Adapters for hosted boards and career pages with embedded JobPosting data."""
from datetime import date, datetime, timedelta, timezone
from contextvars import ContextVar
from concurrent.futures import CancelledError
import json
import re
import subprocess
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

HOSTS = {
    "jobs.ashbyhq.com": "ashby",
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
}


def source_key(value):
    if re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", value):
        return "ashby", value
    if value.rstrip("/") in FEEDS:
        return FEEDS[value.rstrip("/")], value.rstrip("/")
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None:
        raise ValueError("expected an HTTPS career page or Ashby slug")
    if parts.hostname in HOSTS:
        slug = parts.path.strip("/")
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", slug):
            raise ValueError("use the board root URL")
        return HOSTS[parts.hostname], slug
    return "jsonld", parts._replace(fragment="").geturl()


stop_signal = ContextVar("stop_signal", default=None)


def check_stopped():
    signal = stop_signal.get()
    if signal and signal.is_set():
        raise CancelledError()


def download(url):
    check_stopped()
    command = [
        "curl", "-q", "-gfsSL", "--proto", "=https", "--max-redirs", "4",
        "--max-time", "20", "--max-filesize", "25000000", url
    ]
    if stop_signal.get() is None:
        return subprocess.check_output(command)
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        try:
            while True:
                check_stopped()
                try:
                    output, _ = process.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
        except CancelledError:
            process.kill()
            process.communicate()
            raise
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, command)
        return output


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.active = dict(attrs).get("type") == "application/ld+json"

    def handle_data(self, data):
        if self.active:
            self.blocks.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False


def postings(node):
    if isinstance(node, list):
        for item in node:
            yield from postings(item)
    elif isinstance(node, dict):
        if node.get("@type") == "JobPosting":
            yield node
        else:
            for child in node.values():
                yield from postings(child)


def structured_jobs(html, page):
    parser = Scripts()
    parser.feed(html.decode("utf-8", errors="replace"))
    result = []
    for block in parser.blocks:
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for item in postings(data):
            raw = item.get("url")
            if not isinstance(raw, str) or not raw.strip():
                continue
            url = urljoin(page, raw)
            places = item.get("jobLocation")
            locations = []
            for place in places if isinstance(places, list) else [places]:
                if isinstance(place, dict):
                    address = place.get("address")
                    if isinstance(address, dict):
                        locations.extend(v for v in (address.get("addressLocality"),
                                                     address.get("addressCountry")) if isinstance(v, str))
            result.append(dict(id=url, title=item.get("title"), jobUrl=url, applyUrl=url,
                               location=", ".join(locations) or item.get("jobLocationType") or "Unspecified",
                               description=item.get("description"), publishedAt=item.get("datePosted"), isListed=True))
    if not result:
        raise ValueError("no embedded JobPosting entries with links found")
    return {"jobs": result}


def fetch(key):
    kind, board = key
    if kind == "akamai":
        return akamai_jobs()
    if kind in {"remoteok", "jobicy", "arbeitnow"}:
        return public_jobs(kind, board)
    if kind == "ashby":
        return json.loads(download(f"https://api.ashbyhq.com/posting-api/job-board/{board}"))
    if kind == "greenhouse":
        data = json.loads(download(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"))
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise ValueError("missing jobs array")
        return {"jobs": [
            dict(id=str(row.get("id") or ""), title=row.get("title"),
                 location=(row.get("location") or {}).get("name") or "Unspecified",
                 jobUrl=row.get("absolute_url"), applyUrl=row.get("absolute_url"),
                 description=row.get("content"), publishedAt=row.get("first_published"), isListed=True)
            for row in data["jobs"] if isinstance(row, dict)
        ]}
    return structured_jobs(download(board), board)


FEEDS = {
    "https://jobs.akamai.com/en/sites/CX_1": "akamai",
    "https://remoteok.com/api": "remoteok",
    "https://jobicy.com/api/v2/remote-jobs": "jobicy",
    "https://www.arbeitnow.com/api/job-board-api": "arbeitnow",
}
ORACLE = "https://fa-extu-saasfaprod1.fa.ocs.oraclecloud.com"
REST = ORACLE + "/hcmRestApi/resources/latest/recruitingCEJobRequisition"


def oracle_item(query):
    data = json.loads(download(REST + query))
    if not isinstance(data, dict) or not data.get("items"):
        raise ValueError("missing Akamai response")
    return data["items"][0]


def akamai_jobs():
    # Search dates have no timezone. Use a buffer before checking the exact detail timestamp.
    oldest = (datetime.now(timezone.utc) - timedelta(days=2)).date()
    query = ("s?onlyData=true&expand=requisitionList&finder=findReqs;"
             "siteNumber=CX_1,limit=100,sortBy=POSTING_DATES_DESC")
    offset = 0
    jobs = []
    while True:
        page = oracle_item(query + (f",offset={offset}" if offset else ""))
        rows = page.get("requisitionList")
        if not isinstance(rows, list) or page.get("Offset") != offset:
            raise ValueError("unexpected Akamai page")
        for row in rows:
            posted = row.get("PostedDate")
            if posted and date.fromisoformat(posted[:10]) < oldest:
                return {"jobs": jobs}
            ref = str(row["Id"])
            detail = oracle_item(f"Details?onlyData=true&finder=ById;Id={ref},siteNumber=CX_1")
            url = f"{ORACLE}/hcmUI/CandidateExperience/en/sites/CX_1/job/{ref}"
            jobs.append(dict(id=ref, title=row["Title"], location=row.get("PrimaryLocation")
                             or "Unspecified", jobUrl=url, applyUrl=url, isListed=True,
                             description=detail.get("ExternalDescriptionStr"),
                             publishedAt=detail.get("ExternalPostedStartDate") or posted))
        offset += len(rows)
        if not rows or offset >= page["TotalJobsCount"]:
            return {"jobs": jobs}


def public_jobs(kind, board):
    data = json.loads(download(board))
    if kind == "remoteok":
        rows = data
        fields = ("id", "position", "location", "date", "company")
    elif kind == "jobicy":
        rows = data["jobs"]
        fields = ("id", "jobTitle", "jobGeo", "pubDate", "companyName")
    else:
        rows = data["data"]
        fields = ("slug", "title", "location", "created_at", "company_name")
    if not isinstance(rows, list):
        raise ValueError("expected a job list")
    jobs = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("url"):
            continue
        ref, title, location, posted, company = (row.get(f) for f in fields)
        if kind == "arbeitnow" and isinstance(posted, (int, float)):
            posted = datetime.fromtimestamp(posted, timezone.utc).isoformat()
        jobs.append(dict(id=str(ref or row["url"]), title=title, company=company,
                         description=row.get("description") or row.get("jobDescription"),
                         location=location or "Unspecified", publishedAt=posted,
                         jobUrl=row["url"], applyUrl=row["url"], isListed=True))
    return {"jobs": jobs}
