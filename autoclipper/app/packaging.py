"""Long-video packaging for the 30-day calendar: titles, description, tags, thumbnail brief,
and a faceless voiceover script. One Markdown file per day in DATA_DIR/packages/.

Run:  python -m app.packaging --day 2      (or --all)
"""
from __future__ import annotations

import argparse
import csv
import logging
from pathlib import Path

from . import metadata
from .config import load_settings

log = logging.getLogger(__name__)

LENGTH = {
    "Long video": "8 to 10 minutes (about 1,200 to 1,500 spoken words)",
    "Live stream": "a 60-second stream intro plus 5 talking points to hit during the stream",
    "Shorts + review": "five 30-second Shorts scripts (about 70 words each)",
}


def load_calendar(path: Path | None = None) -> list[dict]:
    path = path or metadata.DATA / "calendar.csv"
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def build_prompt(row: dict, keywords: list[dict]) -> str:
    kw = "\n".join(f"- {k['keyword']} ({k['monthly_searches']:,}/mo)" for k in keywords[:25])
    return f"""You package videos for a faceless GTA 6 YouTube channel, @Jerzii87.Gaming.
Write the full package for this calendar entry.

Day {row['day']} ({row['date']}) - {row['type']}
Working title: {row['title']}
Target keyword: {row['keyword']} ({row['monthly_searches']} monthly searches)
Thumbnail idea: {row['thumbnail']}
Notes: {row['notes']}

Keyword list for tags and phrasing:
{kw}

Rules:
- Only describe things the creator will actually show in their own gameplay; where a specific in-game
  detail (a location, price, unlock) must be checked in the game, mark it [VERIFY IN GAME] rather than inventing it.
- No story spoilers past where a new player would be, no ending talk, no cutscene-only segments.
- No graphic-violence framing. Keep it advertiser-friendly.

Output Markdown with exactly these sections:
## Titles (3 options, best first, each under 70 characters, keyword near the front)
## Description (first 2 lines hook + keyword, then a short summary, a chapters block with placeholder timestamps, and 3 hashtags)
## Tags (comma-separated, under 480 characters)
## Thumbnail (3 words max of on-image text, plus the shot to grab from gameplay)
## Pinned comment
## Voiceover script ({LENGTH.get(row['type'], LENGTH['Long video'])}; open with a 5-second hook, include B-roll cues in [brackets], end with a subscribe line)
"""


def package_day(day: int) -> Path:
    s = load_settings()
    s.ensure_dirs()
    row = next((r for r in load_calendar() if int(r["day"]) == day), None)
    if row is None:
        raise ValueError(f"no calendar row for day {day}")
    if not s.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is required for packaging")
    text = metadata.ask_claude(s.anthropic_api_key, s.anthropic_model, build_prompt(row, metadata.load_keywords()), 8000)
    out = s.packages_dir / f"day{day:02d}.md"
    out.write_text(f"# Day {day} - {row['title']}\n\n{text}\n", encoding="utf-8")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", type=int)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    days = [int(r["day"]) for r in load_calendar()] if a.all else [a.day]
    for d in days:
        print(package_day(d))


if __name__ == "__main__":
    main()
