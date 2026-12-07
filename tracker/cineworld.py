target_cinema = (
    config["cinema"].casefold()
    .replace("cineworld", "")
    .strip()
)

matching_sites = []

for site in sites:
    site_name = (
        site.get("name", {}).get("text", "")
        .casefold()
        .replace("cineworld", "")
        .strip()
    )

    if site_name == target_cinema:
        matching_sites.append(site)