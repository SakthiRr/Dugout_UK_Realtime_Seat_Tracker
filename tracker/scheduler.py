
import time
from datetime import datetime
from zoneinfo import ZoneInfo

UK_TIMEZONE = ZoneInfo("Europe/London")
MAX_LATE_SECONDS = 60


def build_capture_schedule(config):
    schedule = []
    business_date = config["business_date"]

    for movie in config["movies"]:
        for capture_time in movie["capture_times"]:
            scheduled_at = datetime.strptime(
                f"{business_date} {capture_time}",
                "%Y-%m-%d %H:%M"
            ).replace(tzinfo=UK_TIMEZONE)

            schedule.append({
                "movie": movie["title"],
                "showtime": movie["time"],
                "capture_time": capture_time,
                "scheduled_at": scheduled_at
            })

    return sorted(schedule, key=lambda item: item["scheduled_at"])


def run_schedule(config, capture_function):
    schedule = build_capture_schedule(config)
    successful_attempts = 0
    skipped = 0

    print("=" * 55)
    print("REAL-TIME CAPTURE SCHEDULER")
    print("Scheduled captures:", len(schedule))
    print("Late-capture tolerance:", MAX_LATE_SECONDS, "seconds")
    print("=" * 55)

    for job in schedule:
        now = datetime.now(UK_TIMEZONE)
        delay = (job["scheduled_at"] - now).total_seconds()

        if delay > 0:
            print(
                f"Waiting for {job['movie']} - "
                f"{job['capture_time']} UK"
            )
            time.sleep(delay)

        actual_time = datetime.now(UK_TIMEZONE)
        lateness = (
            actual_time - job["scheduled_at"]
        ).total_seconds()

        if lateness > MAX_LATE_SECONDS:
            skipped += 1
            print(
                f"SKIPPED {job['movie']} | "
                f"Scheduled: {job['capture_time']} | "
                f"Late by: {lateness:.1f} seconds"
            )
            continue

        print(
            f"Capturing {job['movie']} | "
            f"Scheduled: {job['capture_time']} | "
            f"Actual: {actual_time.strftime('%H:%M:%S')} UK"
        )

        capture_function(job)
        successful_attempts += 1

    print("=" * 55)
    print("SCHEDULER FINISHED")
    print("Capture attempts:", successful_attempts)
    print("Skipped late captures:", skipped)
    print("=" * 55)
