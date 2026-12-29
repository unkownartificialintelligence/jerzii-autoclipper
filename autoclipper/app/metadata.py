"""Claude picks the best moments and writes the title, description, tags, hook and social caption.

Titles are built from the vidIQ keyword list in data/keywords.csv (search demand you pulled).
Works without an API key too: it falls back to keyword-based templates.
"""
from __future__ import annotations

import csv
import json
import logging
import re
from pathlib import Path

from .sources import strip_hashtags

log = logging.getLogger(__name__)

DATA = Path(__file__).resolve().parent.parent / "data"

GTA_WORDS = ("gta", "grand theft auto")


def is_gta(title: str) -> bool:
    t = strip_hashtags(title).lower()
    return any(w in t for w in GTA_WORDS)


RULES = """Rules you must follow:
- Titles: under 70 characters, put the strongest search keyword near the front, use only claims the clip actually shows. No fake "leaks", no invented facts.
- No story spoilers: never mention the ending, deaths of main characters or late-game twists.
- Avoid graphic wording (no "massacre", "slaughter", "kill spree"); YouTube limits ads on shock-violence framing.
- Hook: 2 to 6 punchy words shown on screen in the first 3 seconds.
- Description: 2 short lines plus 3 to 5 hashtags, always including {must_tags}.
- Tags: 8 to 15 tags{tag_source}.
- Name the game the clip is from; never present another game's footage as GTA 6.
- social_caption: one line for TikTok/Reels with 3 to 5 hashtags.
Return only JSON."""


def load_keywords(path: Path | None = None) -> list[dict]:
    path = path or DATA / "keywords.csv"
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        try:
            r["monthly_searches"] = int(r.get("monthly_searches") or 0)
        except ValueError:
            r["monthly_searches"] = 0
    return sorted(rows, key=lambda r: r["monthly_searches"], reverse=True)


def _client(api_key: str):
    import anthropic

    return anthropic.Anthropic(api_key=api_key)


def _json_from(text: str):
    m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
    if not m:
        raise ValueError("no JSON in model reply")
    return json.loads(m.group(1))


def ask_claude(api_key: str, model: str, prompt: str, max_tokens: int = 4000) -> str:
    msg = _client(api_key).messages.create(
        model=model,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
    )
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def choose_and_write(
    candidates: list[dict], source_title: str, keywords: list[dict], k: int, api_key: str, model: str,
    game: str = "",
) -> list[dict]:
    """candidates: [{id, start, end, score, transcript}] -> picks: [{id, hook, title, description, tags, social_caption, reason}]"""
    source_title = strip_hashtags(source_title) or source_title
    gta = is_gta(source_title) or is_gta(game)
    if not gta:
        keywords = []  # GTA search terms would mislabel footage from another game
    if not api_key:
        return fallback_metadata(candidates, keywords, k, source_title if not game else f"{game} - {source_title}")
    kw_lines = "\n".join(f"- {k_['keyword']} ({k_['monthly_searches']:,}/mo)" for k_ in keywords[:30])
    cand_lines = "\n".join(
        f'{{"id": {c["id"]}, "seconds": "{c["start"]:.0f}-{c["end"]:.0f}", "signal_score": {c["score"]:.2f}, '
        f'"transcript": {json.dumps(c["transcript"][:900])}}}'
        for c in candidates
    )
    channel = "a faceless gaming channel focused on GTA 6 (@Jerzii87.Gaming)"
    if gta:
        game_line = "The footage is GTA 6 gameplay."
    elif game:
        game_line = f"The game is {game}. Write for that game's searchers."
    else:
        game_line = ("The source title doesn't name the game. Work out the game from the title and transcripts and "
                     "write for that game's searchers. Call it GTA 6 only if the transcripts clearly show it; "
                     "if you can't tell, don't name a game.")
    rules = RULES.format(
        must_tags="#GTA6 and #Shorts" if gta else "#Shorts and a hashtag for the game",
        tag_source=", mostly taken from the keyword list" if gta else " that people search for this game",
    )
    kw_block = f"High-demand YouTube keywords (monthly searches):\n{kw_lines}\n" if keywords else ""
    prompt = f"""You are the Shorts producer for {channel}.
Source video: "{source_title}"
{game_line}

These are candidate moments found by loudness, action and reaction signals. Pick the {k} with the best
chance of going viral as YouTube Shorts (clear payoff, funny/surprising/impressive, makes sense without context).
Prefer gameplay moments; skip anything that sounds like a pure story cutscene or a menu/loading screen.

Candidates:
{cand_lines}

{kw_block}
{rules}

Return a JSON list, best first:
[{{"id": 0, "reason": "...", "hook": "...", "title": "...", "description": "...", "tags": ["..."], "social_caption": "..."}}]"""
    try:
        picks = _json_from(ask_claude(api_key, model, prompt))
        valid_ids = {c["id"] for c in candidates}
        picks = [p for p in picks if p.get("id") in valid_ids][:k]
        if picks:
            return [_clean(p, gta) for p in picks]
    except Exception as e:  # never stop the pipeline over metadata
        log.warning("Claude metadata failed, using fallback: %s", e)
    return fallback_metadata(candidates, keywords, k, source_title if not game else f"{game} - {source_title}")


def _clean(p: dict, gta: bool = True) -> dict:
    default_title = "GTA 6 Moment You Have to See" if gta else "Gaming Moment You Have to See"
    title = re.sub(r"[<>]", "", str(p.get("title", ""))).strip()[:100] or default_title
    tags = [re.sub(r"[<>]", "", str(t)).strip() for t in p.get("tags", []) if str(t).strip()]
    # YouTube: at most 500 characters of tags in total
    kept, total = [], 0
    for t in tags[:30]:
        if total + len(t) + 1 > 480:
            break
        kept.append(t)
        total += len(t) + 1
    desc = str(p.get("description", "")).strip()
    if "#Shorts" not in desc:
        desc += "\n#Shorts"
    if gta and "#GTA6" not in desc:
        desc += " #GTA6"
    return {
        "id": p["id"],
        "reason": str(p.get("reason", ""))[:300],
        "hook": str(p.get("hook", "")).strip()[:40],
        "title": title,
        "description": desc[:4900],
        "tags": kept,
        "social_caption": str(p.get("social_caption", title + (" #GTA6" if gta else "") + " #gaming #fyp")).strip()[:300],
    }


FALLBACK_HOOKS = ["WAIT FOR IT", "WATCH THIS"]  # nobody has read the clip, so promise nothing specific


def fallback_metadata(candidates: list[dict], keywords: list[dict], k: int, source_title: str = "GTA 6") -> list[dict]:
    best = sorted(candidates, key=lambda c: c["score"], reverse=True)[:k]
    gta = is_gta(source_title)
    out = []
    for i, c in enumerate(best):
        if gta:
            kw = [r["keyword"] for r in keywords if "ending" not in r["keyword"]][:12] or ["gta 6", "gta 6 funny moments"]
            lead = kw[i % len(kw)].title().replace("Gta", "GTA")
            fields = {
                "title": f"{lead}: Live Stream Moment",
                "description": "Straight from the stream. Subscribe for daily GTA 6.\n#GTA6 #Shorts #gaming",
                "tags": kw,
                "social_caption": "GTA 6 moment 🔥 #GTA6 #gaming #fyp",
            }
        else:
            name = re.sub(r"\s*[|\-–].*$", "", source_title or "").strip()[:60] or "Stream"
            fields = {
                "title": f"{name}: Best Moment from the Stream",
                "description": "From the stream archive. Subscribe for daily gaming clips.\n#Shorts #gaming",
                "tags": [name.lower(), "gaming", "gaming clips", "stream highlights", "funny moments"],
                "social_caption": f"{name} 🔥 #gaming #fyp",
            }
        pick = _clean({"id": c["id"], "reason": "highest loudness/action score",
                       "hook": FALLBACK_HOOKS[i % len(FALLBACK_HOOKS)], **fields}, gta)
        out.append({**pick, "needs_title": True})
    return out
