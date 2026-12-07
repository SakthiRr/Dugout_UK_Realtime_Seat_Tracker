from .config import load_config
from .scheduler import run_schedule
from .cineworld import prepare_tracker


def main():
    print("=" * 55)
    print("DUGOUT UK REAL-TIME SEAT TRACKER")
    print("=" * 55)

    config = load_config()
    session, capture_function = prepare_tracker(config)

    try:
        run_schedule(config, capture_function)
    finally:
        session.close()

    print("Tracking session completed.")


if __name__ == "__main__":
    main()