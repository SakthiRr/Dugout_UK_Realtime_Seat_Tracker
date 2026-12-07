import json
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT_DIR / "config" / "movies.json"


def load_config():
    if not CONFIG_FILE.exists():
        raise FileNotFoundError(f"Config file not found: {CONFIG_FILE}")

    with CONFIG_FILE.open("r", encoding="utf-8") as file:
        config = json.load(file)

    if not config.get("cinema"):
        raise ValueError("Cinema name is missing")

    if not config.get("business_date"):
        raise ValueError("Business date is missing")

    movies = config.get("movies", [])

    if not movies:
        raise ValueError("No movies configured")

    for movie in movies:
        for field in ("title", "time", "capture_times"):
            if field not in movie:
                raise ValueError(
                    f"Movie configuration is missing: {field}"
                )

        if len(movie["capture_times"]) != 3:
            raise ValueError(
                f"{movie['title']} must have exactly 3 capture times"
            )

    return config