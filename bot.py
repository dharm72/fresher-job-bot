"""
Fresher Job Bot
---------------
Searches job sites for fresher openings and sends the newest ones to Telegram.
All settings live in config.yaml. Already-sent jobs are remembered in sent_jobs.json.

Environment variables (set as GitHub Secrets):
  TELEGRAM_BOT_TOKEN  - token from @BotFather
  TELEGRAM_CHAT_ID    - your chat id
  DRY_RUN=1           - optional: print messages instead of sending them
"""

import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pandas as pd
import requests
import yaml
from jobspy import scrape_jobs

BASE = Path(__file__).parent
CONFIG_FILE = BASE / "config.yaml"
SENT_FILE = BASE / "sent_jobs.json"
MAX_REMEMBERED = 3000  # keep the history file small
IST = timezone(timedelta(hours=5, minutes=30))

SITE_LABELS = {
    "linkedin": "LinkedIn", "indeed": "Indeed", "naukri": "Naukri",
    "google": "Google Jobs", "glassdoor": "Glassdoor",
}


# ---------------------------------------------------------------- helpers
def load_config() -> dict:
    with open(CONFIG_FILE, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("designations", ["Software Engineer"])
    cfg.setdefault("jobs_per_day", 10)
    cfg.setdefault("sites", ["linkedin", "indeed", "naukri"])
    cfg.setdefault("country", "India")
    # accept either "locations: [..]" or the older single "location: X"
    locs = cfg.get("locations") or cfg.get("location") or cfg["country"]
    cfg["locations"] = [locs] if isinstance(locs, str) else list(locs)
    cfg.setdefault("hours_old", 48)
    cfg.setdefault("add_fresher_keyword", True)
    cfg.setdefault("max_experience_years", 1)
    cfg.setdefault("exclude_title_words", [])
    cfg.setdefault("fetch_per_site", 25)
    cfg["sites"] = [s.strip().lower() for s in cfg["sites"]]
    return cfg


def load_sent() -> list:
    if SENT_FILE.exists():
        try:
            return json.loads(SENT_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return []


def save_sent(sent: list) -> None:
    SENT_FILE.write_text(json.dumps(sent[-MAX_REMEMBERED:], indent=0), encoding="utf-8")


def clean_url(url: str) -> str:
    """Strip tracking params so the same job isn't sent twice."""
    url = str(url or "").strip()
    if "linkedin.com/jobs/view" in url:
        return url.split("?")[0]
    return url


def title_is_excluded(title: str, words: list) -> bool:
    t = f" {str(title).lower()} "
    for w in words:
        w = str(w).lower().strip()
        if not w:
            continue
        # whole-word match for plain words, substring for things like "5+"
        if re.fullmatch(r"[a-z]+", w):
            if re.search(rf"\b{re.escape(w)}\b", t):
                return True
        elif w in t:
            return True
    return False


def min_experience(value) -> float | None:
    """'0-2 Yrs' -> 0 ; '3-5 years' -> 3 ; unknown -> None"""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    m = re.search(r"(\d+)", str(value))
    return float(m.group(1)) if m else None


# ---------------------------------------------------------------- scraping
LINKEDIN_GAP = 10     # seconds between LinkedIn searches
LINKEDIN_RETRY = 45   # seconds to wait before retrying a blocked LinkedIn search


def is_remote_loc(location: str) -> bool:
    return location.strip().lower() in ("remote", "work from home", "wfh")


def fetch(site: str, term: str, location: str, cfg: dict, results: int) -> pd.DataFrame:
    remote = is_remote_loc(location)
    google_term = (f"{term} remote work from home jobs in {cfg['country']} since yesterday" if remote
                   else f"{term} jobs in {location} since yesterday")
    try:
        df = scrape_jobs(
            site_name=[site],
            search_term=f"{term} remote" if (remote and site == "naukri") else term,
            google_search_term=google_term,
            location=cfg["country"] if remote else location,
            is_remote=remote,
            results_wanted=results,
            hours_old=int(cfg["hours_old"]),
            country_indeed=cfg["country"],
            verbose=0,
        )
    except Exception as e:  # noqa: BLE001
        print(f"  {site:<10} failed ({location}): {str(e)[:150]}")
        return pd.DataFrame()
    print(f"  {site:<10} {len(df):>3} results  '{term}' @ {location}")
    return df


def guess_designation(title: str, designations: list) -> str:
    """LinkedIn searches all titles at once - tag each job with the closest one."""
    t = re.sub(r"[^a-z ]", " ", str(title).lower())
    best, score = designations[0], 0
    for d in designations:
        words = d.lower().split()
        s = sum(w in t.split() for w in words) / len(words)
        if s > score:
            best, score = d, s
    return best


def linkedin_search(location: str, cfg: dict) -> pd.DataFrame:
    """ONE LinkedIn search per location covering every designation, with a retry if blocked."""
    titles = " OR ".join(f'"{d}"' for d in cfg["designations"])
    term = f"({titles}) fresher" if cfg["add_fresher_keyword"] else titles
    results = min(int(cfg["fetch_per_site"]) * len(cfg["designations"]), 60)
    df = fetch("linkedin", term, location, cfg, results)
    if df.empty:  # usually a 429 block - wait and try once more
        print(f"  linkedin   waiting {LINKEDIN_RETRY}s and retrying...")
        time.sleep(LINKEDIN_RETRY)
        df = fetch("linkedin", term, location, cfg, results)
    time.sleep(LINKEDIN_GAP)
    if not df.empty:
        df["designation"] = df["title"].map(lambda t: guess_designation(t, cfg["designations"]))
    return df


def collect(cfg: dict) -> pd.DataFrame:
    frames = []
    for loc in map(str, cfg["locations"]):
        for site in cfg["sites"]:  # one site at a time so a blocked site doesn't stop the rest
            if site == "linkedin":
                frames.append(linkedin_search(loc, cfg))
                continue
            for d in cfg["designations"]:
                term = f"{d} fresher" if cfg["add_fresher_keyword"] else d
                df = fetch(site, term, loc, cfg, int(cfg["fetch_per_site"]))
                if not df.empty:
                    df["designation"] = d
                    frames.append(df)
                time.sleep(2)
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def filter_jobs(df: pd.DataFrame, cfg: dict, sent: set) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.copy()
    df["job_url"] = df["job_url"].map(clean_url)
    df = df[df["job_url"].astype(bool)]
    df = df.drop_duplicates(subset="job_url")
    # same job posted on several sites -> keep one
    df["_key"] = (df["title"].astype(str).str.lower().str.strip() + "|" +
                  df["company"].astype(str).str.lower().str.strip())
    df = df.drop_duplicates(subset="_key")
    df = df[~df["job_url"].isin(sent)]
    df = df[~df["title"].map(lambda t: title_is_excluded(t, cfg["exclude_title_words"]))]

    if "experience_range" in df.columns:  # Naukri gives this
        max_exp = float(cfg["max_experience_years"])
        mins = df["experience_range"].map(min_experience)
        df = df[mins.isna() | (mins <= max_exp)]

    df["_date"] = pd.to_datetime(df.get("date_posted"), errors="coerce")
    return df.sort_values("_date", ascending=False, na_position="last")


def pick(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Take jobs round-robin across designations so every title gets a share."""
    n = int(cfg["jobs_per_day"])
    if df.empty:
        return df
    groups = [g for _, g in df.groupby("designation", sort=False)]
    chosen, i = [], 0
    while len(chosen) < n and any(i < len(g) for g in groups):
        for g in groups:
            if i < len(g) and len(chosen) < n:
                chosen.append(g.iloc[i])
        i += 1
    return pd.DataFrame(chosen)


# ---------------------------------------------------------------- telegram
def val(row, col) -> str:
    v = row.get(col) if hasattr(row, "get") else None
    if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).lower() in ("nan", "none", "nat"):
        return ""
    return str(v)


def format_job(i: int, row) -> str:
    e = html.escape
    lines = [f"<b>{i}. {e(val(row, 'title'))}</b>"]
    company = val(row, "company")
    if company:
        lines.append(f"🏢 {e(company)}")
    loc = val(row, "location")
    is_remote = val(row, "is_remote").lower() == "true"
    if loc or is_remote:
        lines.append(f"📍 {e(loc)}" + ("  🏠 Remote" if is_remote else ""))
    exp = val(row, "experience_range")
    if exp:
        lines.append(f"🎓 {e(exp)}")
    date = val(row, "date_posted")
    site = SITE_LABELS.get(val(row, "site"), val(row, "site").title())
    lines.append(f"🌐 {e(site)}" + (f"  •  🗓 {e(date[:10])}" if date else ""))
    lines.append(f'🔗 <a href="{e(val(row, "job_url"))}">Apply here</a>')
    return "\n".join(lines)


def send(text: str) -> None:
    if os.getenv("DRY_RUN") == "1":
        print("\n----- TELEGRAM -----\n" + text)
        return
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": True},
        timeout=30,
    )
    if not r.ok:
        print("Telegram error:", r.status_code, r.text)
        r.raise_for_status()
    time.sleep(1)  # stay well inside Telegram's rate limit


# ---------------------------------------------------------------- main
def main() -> int:
    cfg = load_config()
    sent_list = load_sent()
    sent = set(sent_list)
    today = datetime.now(IST).strftime("%d %b %Y")
    print(f"Config: {cfg['designations']} | {cfg['locations']} | sites={cfg['sites']} | "
          f"jobs_per_day={cfg['jobs_per_day']}")

    df = collect(cfg)
    print(f"Fetched {len(df)} jobs in total")

    df = filter_jobs(df, cfg, sent)
    print(f"{len(df)} new fresher jobs after filtering")
    picked = pick(df, cfg)

    if picked.empty:
        send(f"🤷 <b>No new fresher jobs found today</b> ({today}).\n"
             f"Searched: {html.escape(', '.join(cfg['designations']))}")
        return 0

    send(f"💼 <b>{len(picked)} fresher jobs for you</b> — {today}\n"
         f"<i>{html.escape(', '.join(cfg['designations']))}</i>\n"
         f"📍 {html.escape(' + '.join(map(str, cfg['locations'])))}")
    for i, (_, row) in enumerate(picked.iterrows(), start=1):
        send(format_job(i, row))
        sent_list.append(row["job_url"])

    if os.getenv("DRY_RUN") != "1":
        save_sent(sent_list)
    print(f"Sent {len(picked)} jobs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
