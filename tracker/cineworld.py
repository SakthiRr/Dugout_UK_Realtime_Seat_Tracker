
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from curl_cffi import requests


HOME_URL = "https://web.cineworld.co.uk/"
API_BASE = "https://digital-api.cineworld.co.uk/ocapi/v1/"

UK_TZ = ZoneInfo("Europe/London")

HISTORY_FILE = Path("data/realtime/seat_history.jsonl")
FAILURE_FILE = Path("data/realtime/seat_failures.jsonl")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def save_jsonl(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def get_headers(session):
    print("Connecting to Cineworld...")

    response = session.get(HOME_URL, timeout=30)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    script = soup.select_one("script#__NEXT_DATA__")

    if not script:
        raise RuntimeError("Cineworld guest token not found")

    data = json.loads(script.string or script.get_text())
    token = data["props"]["pageProps"]["environment"]["gasToken"]

    return {
        "Authorization": f"Bearer {token}",
        "Connect-Region-Code": "GB",
        "Accept": "application/json",
        "Origin": "https://web.cineworld.co.uk",
        "Referer": HOME_URL
    }


def parse_start_time(value):
    return datetime.fromisoformat(
        value.replace("Z", "+00:00")
    ).astimezone(UK_TZ)


def discover_target_shows(session, headers, config):
    response = session.get(
        API_BASE + "sites",
        headers=headers,
        timeout=30
    )
    response.raise_for_status()

    sites = response.json().get("sites", [])
    target_cinema = config["cinema"].casefold()

    matching_sites = [
        site for site in sites
        if site.get("name", {}).get("text", "").casefold()
        == target_cinema
    ]

    if not matching_sites:
        raise RuntimeError(
            f"Cinema not found: {config['cinema']}"
        )

    found = {}

    for site in matching_sites:
        cinema_id = str(site["id"]).zfill(3)

        response = session.get(
            API_BASE + f"showtimes/by-business-date/"
            f"{config['business_date']}",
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
            show_id = show.get("id")
            starts_at = show.get("schedule", {}).get("startsAt")

            if not show_id or not starts_at:
                continue

            local_start = parse_start_time(starts_at)

            for movie in config["movies"]:
                title_matches = (
                    movie["title"].casefold() in film_name.casefold()
                )
                time_matches = (
                    local_start.strftime("%H:%M") == movie["time"]
                )
                date_matches = (
                    local_start.date().isoformat()
                    == config["business_date"]
                )

                if title_matches and time_matches and date_matches:
                    found[movie["title"]] = {
                        "target_film": movie["title"],
                        "film": film_name,
                        "cinema": config["cinema"],
                        "cinema_id": cinema_id,
                        "showtime_id": show_id,
                        "business_date": config["business_date"],
                        "starts_at": starts_at
                    }

    missing = [
        movie["title"]
        for movie in config["movies"]
        if movie["title"] not in found
    ]

    if missing:
        raise RuntimeError(
            "Could not match these screenings: " + ", ".join(missing)
        )

    return found


def capture_seats(session, headers, show, job):
    response = session.get(
        API_BASE
        + f"showtimes/{show['showtime_id']}/seat-availability",
        headers=headers,
        timeout=30
    )

    if response.status_code == 429:
        raise RuntimeError("Cineworld rate limit reached (429)")

    response.raise_for_status()

    payload = response.json()
    seats = payload.get("seatAvailabilities", [])

    if not isinstance(seats, list) or not seats:
        raise RuntimeError("No seat availability data returned")

    statuses = {}

    for seat in seats:
        seat_id = seat.get("seatId") or seat.get("id")

        if seat_id:
            statuses[str(seat_id)] = seat.get("status", "Unknown")

    if not statuses:
        raise RuntimeError("No identifiable seats returned")

    record = {
        **show,
        "captured_at": utc_now(),
        "scheduled_capture_time_uk": job["capture_time"],
        "scheduled_at": job["scheduled_at"].isoformat(),
        "total_seats": len(statuses),
        "seat_statuses": statuses,
        "status_counts": dict(Counter(statuses.values())),
        "cache_status": response.headers.get(
            "CF-Cache-Status", "Unknown"
        )
    }

    return record


def prepare_tracker(config):
    session = requests.Session(impersonate="chrome")

    try:
        headers = get_headers(session)
        shows = discover_target_shows(session, headers, config)

        print("Matched screenings:", len(shows))

        for title, show in shows.items():
            print(
                title,
                "|",
                show["cinema"],
                "|",
                show["showtime_id"]
            )

    except Exception:
        session.close()
        raise

    def capture_function(job):
        title = job["movie"]
        show = shows[title]

        try:
            record = capture_seats(
                session, headers, show, job
            )
            save_jsonl(HISTORY_FILE, record)

            print(
                "SUCCESS:",
                title,
                "| Seats:",
                record["total_seats"],
                "| Statuses:",
                record["status_counts"]
            )

        except Exception as error:
            save_jsonl(FAILURE_FILE, {
                "movie": title,
                "showtime_id": show["showtime_id"],
                "scheduled_capture_time_uk": job["capture_time"],
                "failed_at": utc_now(),
                "reason": str(error)
            })

            print("CAPTURE FAILED:", title, str(error))

    return session, capture_function
