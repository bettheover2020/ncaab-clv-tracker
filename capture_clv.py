
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

URL = (
    "https://site.api.espn.com/apis/site/v2/sports/"
    "basketball/mens-college-basketball/scoreboard"
)
CENTRAL = ZoneInfo("America/Chicago")
PROVIDER_ID = "100"
OUT_DIR = Path("snapshots")

COLUMNS = [
    "capture_utc", "capture_central", "slate_date_central",
    "game_id", "home_team", "away_team",
    "tipoff_utc", "tipoff_central",
    "minutes_before_tipoff", "status",
    "sportsbook", "provider_id", "total", "source"
]


def get_dk_total(competition):
    odds = competition.get("odds") or []
    if isinstance(odds, dict):
        odds = [odds]

    for entry in odds:
        provider = entry.get("provider") or {}
        if str(provider.get("id")) != PROVIDER_ID:
            continue

        value = entry.get("overUnder")
        try:
            total = float(value)
        except (ValueError, TypeError):
            return None

        if 0 < total < 400:
            return total

    return None


def get_team(competitors, side):
    for item in competitors:
        if item.get("homeAway") == side:
            return (item.get("team") or {}).get("displayName", "")
    return ""


def main():
    now = datetime.now(timezone.utc)
    local = now.astimezone(CENTRAL)
    date_key = local.strftime("%Y%m%d")
    date_label = local.strftime("%Y-%m-%d")

    response = requests.get(
        URL,
        params={
            "dates": date_key,
            "groups": "50",
            "limit": 500,
        },
        timeout=30,
    )
    response.raise_for_status()

    events = response.json().get("events")
    if not isinstance(events, list):
        raise RuntimeError("ESPN returned an invalid scoreboard")

    rows = []
    missing_dk = 0

    for event in events:
        competitions = event.get("competitions") or []
        if not competitions:
            continue

        competition = competitions[0]
        status = competition.get("status") or event.get("status") or {}
        status_name = (status.get("type") or {}).get("name")

        if status_name != "STATUS_SCHEDULED":
            continue

        tipoff = pd.to_datetime(
            event.get("date"), utc=True, errors="coerce"
        )
        if pd.isna(tipoff):
            continue

        if tipoff.to_pydatetime() <= now:
            continue

        total = get_dk_total(competition)
        if total is None:
            missing_dk += 1
            continue

        competitors = competition.get("competitors") or []

        rows.append({
            "capture_utc": now.isoformat(),
            "capture_central": local.isoformat(),
            "slate_date_central": date_label,
            "game_id": str(event.get("id", "")),
            "home_team": get_team(competitors, "home"),
            "away_team": get_team(competitors, "away"),
            "tipoff_utc": tipoff.isoformat(),
            "tipoff_central": tipoff.tz_convert(CENTRAL).isoformat(),
            "minutes_before_tipoff": round(
                (tipoff.to_pydatetime() - now).total_seconds() / 60, 2
            ),
            "status": status_name,
            "sportsbook": "DraftKings",
            "provider_id": PROVIDER_ID,
            "total": total,
            "source": "ESPN_SCOREBOARD",
        })

    print("ESPN events:", len(events))
    print("Valid DraftKings snapshots:", len(rows))
    print("Scheduled games missing DraftKings totals:", missing_dk)

    if not rows:
        print("No valid snapshots available. No CSV created.")
        return

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    output = OUT_DIR / f"dk_totals_{date_label}.csv"

    new = pd.DataFrame(rows, columns=COLUMNS)

    if output.exists():
        old = pd.read_csv(
            output,
            dtype={"game_id": str, "provider_id": str},
        )
        if list(old.columns) != COLUMNS:
            raise RuntimeError("Existing snapshot schema mismatch")
        combined = pd.concat([old, new], ignore_index=True)
    else:
        combined = new

    combined = combined.drop_duplicates(
        subset=["capture_utc", "game_id", "provider_id"],
        keep="first",
    ).sort_values(["capture_utc", "game_id"])

    temporary = output.with_suffix(".csv.tmp")
    combined.to_csv(temporary, index=False)
    os.replace(temporary, output)

    print("Saved:", output)
    print("Total stored observations:", len(combined))


if __name__ == "__main__":
    main()
