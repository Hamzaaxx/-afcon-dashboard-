# scrape_afcon.py
import sys
import time
import random
import requests
from bs4 import BeautifulSoup
import pandas as pd
from pathlib import Path
from urllib.parse import urljoin
from requests.adapters import HTTPAdapter, Retry

# ------------------ CONFIG ------------------
# Mode 1: If you already have a list of team squad URLs, put them in team_urls.txt (one URL per line).
# Mode 2: If you set TOURNAMENT_URL to a Transfermarkt tournament page that lists teams, the script will try to discover team squad pages.
TEAM_URLS_FILE = "team_urls.txt"   # file with one squad URL per line (preferred)
TOURNAMENT_URL = None  # e.g. "https://www.transfermarkt.fr/coupe-dafrique-des-nations/spielplan/wettbewerb/CFN" or set to None
OUTPUT_CSV = "afcon_all_players.csv"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

# polite rate limiting
MIN_DELAY = 0.6
MAX_DELAY = 1.6

# retries for network requests
RETRY_STRATEGY = Retry(
    total=3,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET", "POST"]
)

# ---------- helpers ----------
def requests_session():
    s = requests.Session()
    s.headers.update(HEADERS)
    s.mount("https://", HTTPAdapter(max_retries=RETRY_STRATEGY))
    s.mount("http://", HTTPAdapter(max_retries=RETRY_STRATEGY))
    return s

def polite_sleep():
    time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

def get_soup(url, session):
    try:
        r = session.get(url, timeout=15)
        r.raise_for_status()
        return BeautifulSoup(r.text, "html.parser")
    except Exception as e:
        print(f"[ERROR] fetching {url}: {e}")
        return None

# ---------- parsing functions ----------
def parse_squad_page(url, session, team_label=None):
    """
    Parse a Transfermarkt squad page and return a list of player dicts.
    The function is defensive: it handles common markup variations.
    """
    soup = get_soup(url, session)
    if not soup:
        return []

    players = []
    # The squad table often uses <table class="items"> with player rows having classes odd/even
    table = soup.find("table", class_="items")
    if table:
        rows = table.find_all("tr", class_=["odd", "even"])
    else:
        # fallback: try to find tbody rows
        rows = soup.select("table tr")
        if not rows:
            print(f"[WARN] No player table found on {url}")
            return []

    for row in rows:
        try:
            # name
            name_tag = row.find("td", class_="hauptlink")
            if not name_tag:
                # alternative: link within the row
                a = row.find("a")
                name = a.get_text(strip=True) if a else None
            else:
                name = name_tag.get_text(strip=True)

            # position: sometimes in "posrela" or "inline-table"
            pos = None
            pos_tag = row.find("td", class_="posrela") or row.find("td", class_="zentriert")
            if pos_tag:
                pos_text = pos_tag.get_text(" ", strip=True)
                # attempt to detect position words like "GK", "DF", "MF", "FW", or full names
                pos = pos_text

            # age: often in a 'zentriert' column (several zentriert columns exist)
            age = None
            zentriert = row.find_all("td", class_="zentriert")
            if zentriert and len(zentriert) >= 1:
                # heuristics: age is often the second zentriert column after shirt number or nationality
                for t in zentriert:
                    txt = t.get_text(strip=True)
                    if txt.isdigit() and 15 <= int(txt) <= 50:
                        age = txt
                        break

            # market value: often in td class 'rechts hauptlink' or 'rechts'
            mv = None
            mv_tag = row.find("td", class_="rechts hauptlink") or row.find("td", class_="rechts")
            if mv_tag:
                mv = mv_tag.get_text(strip=True)
            else:
                # sometimes it's inside a span with class 'marktwert'
                mv_span = row.find("span", class_="marktwert")
                if mv_span:
                    mv = mv_span.get_text(strip=True)

            # club (if present in the row as a link)
            club = None
            club_tag = row.find("td", class_="no-border-links") or row.find("td", class_="vereinprofil_tooltip")
            if club_tag:
                club = club_tag.get_text(strip=True)

            # nationality: often an img alt or a span with class 'flaggenrahmen'
            nationality = None
            nat_img = row.find("img", alt=True)
            if nat_img:
                nationality = nat_img.get("alt")

            # If name missing, skip
            if not name:
                continue

            player = {
                "team_page_url": url,
                "team": team_label if team_label else extract_team_from_url(url),
                "name": name,
                "age": age if age is not None else "N/A",
                "position": pos if pos else "N/A",
                "club": club if club else "N/A",
                "market_value": mv if mv else "N/A",
                "nationality": nationality if nationality else "N/A",
            }
            players.append(player)
        except Exception as e:
            print(f"[WARN] skipped a row due to parse error: {e}")
            continue

    return players

def extract_team_from_url(url):
    # attempt to get last meaningful path segment (slug) as team identifier
    try:
        p = url.rstrip("/").split("/")[-1]
        return p
    except:
        return url

# If the tournament page contains team links, we attempt to find them.
def discover_team_squad_urls_from_tournament(tournament_url, session):
    print(f"[INFO] Attempting to discover team pages from tournament page: {tournament_url}")
    soup = get_soup(tournament_url, session)
    if not soup:
        return []

    team_urls = set()
    # Many Transfermarkt tournament pages have links to teams with href containing '/mannschaft/' or '/verein/'
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/mannschaft/" in href or "/verein/" in href or "/nationalmannschaft/" in href:
            # often hrefs are relative; build absolute
            abs_url = urljoin("https://www.transfermarkt.fr", href)
            # We want the squad page (often the team page with '/kader/verein/{id}/saison_id/{year}/plus/1')
            # If 'kader' isn't present, try to convert a team page to its 'kader' variant heuristically
            if "kader" in abs_url:
                team_urls.add(abs_url.split("?")[0])
            else:
                # try to craft a squad/kader URL: append '/kader/' pattern if possible
                # This heuristic might need adjusting per tournament site layout.
                # We'll include the base team URL and later try parsing it
                team_urls.add(abs_url.split("?")[0])
    print(f"[INFO] Discovered {len(team_urls)} candidate team URLs (may include duplicates/irrelevant links).")
    return list(team_urls)

# ------------------ main ------------------
def main():
    session = requests_session()

    # load team URLs from file if present
    team_urls = []
    if Path(TEAM_URLS_FILE).exists():
        with open(TEAM_URLS_FILE, "r", encoding="utf-8") as fh:
            for line in fh:
                u = line.strip()
                if u:
                    team_urls.append(u)
        print(f"[INFO] Loaded {len(team_urls)} URLs from {TEAM_URLS_FILE}.")

    # if none and TOURNAMENT_URL provided, try discover
    if not team_urls and TOURNAMENT_URL:
        discovered = discover_team_squad_urls_from_tournament(TOURNAMENT_URL, session)
        # Filter discovered to likely squad pages (heuristic)
        # Prefer links that contain 'kader' or 'kader/verein'
        filtered = [u for u in discovered if "kader" in u or "squad" in u or "/mannschaft/" in u or "/verein/" in u]
        team_urls = filtered if filtered else discovered
        print(f"[INFO] Using {len(team_urls)} team URLs discovered from tournament page.")

    if not team_urls:
        print("[ERROR] No team URLs found. Put squad/team URLs in team_urls.txt or set TOURNAMENT_URL.")
        sys.exit(1)

    all_players = []
    seen_urls = set()

    for idx, team_url in enumerate(team_urls, 1):
        # Try to normalize to a squad/kader URL. If team_url points to a team page, try to find a 'kader' link on that page.
        if team_url in seen_urls:
            continue
        print(f"[INFO] ({idx}/{len(team_urls)}) Processing {team_url}")
        polite_sleep()
        soup = get_soup(team_url, session)
        squad_url_candidates = []
        if soup:
            # If this page already looks like a squad page (has table.items), parse directly
            if soup.find("table", class_="items"):
                squad_url_candidates.append(team_url)
            else:
                # try to find a link on the team page that leads to the squad/kader
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    if "kader" in href or "kader/verein" in href:
                        squad_url_candidates.append(urljoin("https://www.transfermarkt.fr", href))
                # fallback: use original team_url
                if not squad_url_candidates:
                    squad_url_candidates.append(team_url)

        # dedupe
        squad_url_candidates = list(dict.fromkeys(squad_url_candidates))
        for sq in squad_url_candidates:
            if sq in seen_urls:
                continue
            # polite delay before each squad fetch
            polite_sleep()
            players = parse_squad_page(sq, session, team_label=extract_team_from_url(team_url))
            if players:
                print(f"[INFO] Found {len(players)} players on {sq}")
                all_players.extend(players)
            else:
                print(f"[WARN] No players parsed from {sq}")
            seen_urls.add(sq)

    # create DataFrame and save
    if not all_players:
        print("[ERROR] No players collected. Exiting.")
        sys.exit(1)

    df = pd.DataFrame(all_players)

    # Optional: Normalize market_value strings, or produce numeric column using your clean_market_value
    # Here's a simple numeric parse (reuse your existing function if you want)
    import re
    def parse_value_to_eur(v):
        if not v or v in {"N/A", "-", ""}:
            return 0.0
        s = str(v)
        s = s.replace("€", "").replace("EUR", "").strip()
        # convert "2,5 Mio." or "2.5m" or "500k" etc
        s = s.lower().replace(".", "").replace("mio", "m").replace("m ", "m")
        try:
            if "m" in s:
                num = float(s.replace("m", "").replace(",", "."))
                return num * 1_000_000.0
            elif "k" in s:
                num = float(s.replace("k", "").replace(",", "."))
                return num * 1_000.0
            else:
                # numeric value (may have commas)
                num = float(s.replace(",", "."))
                return num
        except:
            # fallback: extract first number
            m = re.search(r"[\d\.,]+", s)
            if m:
                try:
                    return float(m.group(0).replace(",", "."))
                except:
                    return 0.0
            return 0.0

    df["market_value_eur"] = df["market_value"].apply(parse_value_to_eur)

    # Save CSV
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    print(f"[DONE] Saved {len(df)} player rows to {OUTPUT_CSV}")

if __name__ == "__main__":
    main()
