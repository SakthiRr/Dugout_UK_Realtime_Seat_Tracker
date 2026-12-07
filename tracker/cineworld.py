
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from curl_cffi import requests

HOME_URL = "https://web.cineworld.co.uk/"
API_BASE = "https://digital-api.cineworld.co.uk/ocapi/v1/"
UK_TZ = ZoneInfo("Europe/London")

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT_DIR / "data" / "realtime"
HISTORY_FILE = OUTPUT_DIR / "seat_history.jsonl"
FAILURE_FILE = OUTPUT_DIR / "seat_failures.jsonl"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def save_jsonl(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def normalize(value):
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def get_headers(session):
    print("Fetching Cineworld guest token...")

    response = session.get(HOME_URL, timeout=30)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    script = soup.select_one("script#__NEXT_DATA__")

    if not script:
        raise RuntimeError("Cineworld guest-token data was not found.")

    data = json.loads(script.string or script.get_text())
    token = data["props"]["pageProps"]["environment"]["gasToken"]

    return {
        "Authorization": f"Bearer {token}",
        "Connect-Region-Code": "GB",
        "Accept": "application/json",
        "Origin": "https://web.cineworld.co.uk",
        "Referer": "https://web.cineworld.co.uk/",
    }


def discover_target_shows(config, session, headers):
    response = session.get(
        API_BASE + "sites",
        headers=headers,
        timeout=30
    )
    response.raise_for_status()

    sites = response.json().get("sites", [])

    target_cinema = normalize(
        config["cinema"].replace("Cineworld", "")
    )

    matching_sites = []

    for site in sites:
        site_name = site.get("name", {}).get("text", "")

        if normalize(site_name.replace("Cineworld", "")) == target_cinema:
            matching_sites.append(site)

    if not matching_sites:
        raise RuntimeError(
            f"Cinema not found: {config['cinema']}"
        )

    business_date = config["business_date"]

    wanted = {
        movie["title"]: movie["time"]
        for movie in config["movies"]
    }

    found = {}

    for site in matching_sites:
        cinema_id = str(site.get("id", "")).zfill(3)
        cinema_name = site.get("name", {}).get("text", "")

        response = session.get(
            API_BASE + f"showtimes/by-business-date/{business_date}",
            params={"siteIds": cinema_id},
            headers=headers,
            timeout=30
        )
        response.raise_for_status()

        payload = response.json()

        films = {
            film.get("id"): film.get("title", {}).get("text", "")
            for film in payload.get("relatedData", {}).get("films", [])
        }

        for show in payload.get("showtimes", []):
            film_name = films.get(show.get("filmId"), "")
            starts_at = show.get("schedule", {}).get("startsAt")
            show_id = show.get("id")

            if not film_name or not starts_at or not show_id:
                continue

            start_dt = datetime.fromisoformat(
                starts_at.replace("Z", "+00:00")
            ).astimezone(UK_TZ)

            if start_dt.date().isoformat() != business_date:
                continue

            for title, showtime in wanted.items():
                target = normalize(title)
                actual = normalize(film_name)

                if target not in actual and actual not in target:
                    continue

                if start_dt.strftime("%H:%M") != showtime:
                    continue

                found[title] = {
                    "target_film": title,
                    "film": film_name,
                    "cinema": cinema_name,
                    "cinema_id": cinema_id,
                    "showtime_id": show_id,
                    "business_date": business_date,
                    "starts_at": starts_at,
                    "showtime": showtime,
                    "booking_url": (
                        "https://web.cineworld.co.uk/order/showtimes/"
                        + show_id + "/seats"
                    ),
                }

    missing = [
        title for title in wanted
        if title not in found
    ]

    if missing:
        raise RuntimeError(
            f"Could not match configured screenings: {missing}. "
            f"Matched: {list(found)}"
        )

    print(f"Matched {len(found)} screenings:")

    for title, show in found.items():
        print(
            title,
            "|",
            show["cinema"],
            "|",
            show["showtime"],
            "|",
            show["showtime_id"]
        )

    return found


def capture_seats(session, headers, show, job):
    response = session.get(
        API_BASE + f"showtimes/{show['showtime_id']}/seat-availability",
        headers=headers,
        timeout=30
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Seat API returned HTTP {response.status_code}"
        )

    payload = response.json()
    seats = payload.get("seatAvailabilities", [])

    if not isinstance(seats, list) or not seats:
        raise RuntimeError("Seat API returned no seat records.")

    statuses = {}

    for seat in seats:
        seat_id = seat.get("seatId") or seat.get("id")

        if seat_id is not None:
            statuses[str(seat_id)] = seat.get("status", "Unknown")

    if not statuses:
        raise RuntimeError("No identifiable seats in seat-map response.")

    actual_uk = datetime.now(UK_TZ)

    return {
        **show,
        "capture_round_time": job["capture_time"],
        "scheduled_capture_at": job["scheduled_at"].isoformat(),
        "captured_at_utc": utc_now(),
        "captured_at_uk": actual_uk.isoformat(),
        "total_seats": len(statuses),
        "seat_statuses": statuses,
        "status_counts": dict(Counter(statuses.values())),
        "cache_status": response.headers.get(
            "CF-Cache-Status", "Unknown"
        ),
    }


def prepare_tracker(config):
    session = requests.Session(impersonate="chrome")

    try:
        headers = get_headers(session)
        shows = discover_target_shows(config, session, headers)
    except Exception:
        session.close()
        raise

    def capture_function(job):
        show = shows.get(job["movie"])

        if not show:
            raise RuntimeError(
                f"No discovered screening for {job['movie']}"
            )

        try:
            record = capture_seats(
                session, headers, show, job
            )

            save_jsonl(HISTORY_FILE, record)

            print(
                f"Saved {job['movie']}: "
                f"{record['total_seats']} seats | "
                f"{record['status_counts']} | "
                f"{record['captured_at_uk']}"
            )

        except Exception as error:
            failure = {
                "movie": job["movie"],
                "showtime": job["showtime"],
                "capture_time": job["capture_time"],
                "failed_at_utc": utc_now(),
                "error_type": type(error).__name__,
                "error": str(error),
            }

            save_jsonl(FAILURE_FILE, failure)

            print(
                f"FAILED {job['movie']} at "
                f"{job['capture_time']}: {error}"
            )

    return session, capture_function
