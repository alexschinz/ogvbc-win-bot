"""Pure logic: who is an OG team, is a match a tweetable win, and the tweet text."""
import os

MAX_WEIGHT = 280


class NotPublished(Exception):
    """The event exists but has no results/schedule published yet. Not an error:
    run.py prints one line and exits 0 so scheduled runs stay green before a tournament."""

TEMPLATES = [
    "{og} takes down {opp} {scores}!",
    "{og} is victorious against {opp}, {scores}!",
    "{og} wins against {opp} {scores}!",
    "Big win for {og}! They beat {opp} {scores}.",
    "{og} gets the win over {opp}, {scores}.",
    "Another one for {og}: a {scores} win over {opp}.",
    "{og} comes out on top against {opp} {scores}!",
    "W for {og} over {opp}, {scores}! Proud of these guys.",
]


def is_og_team(club_name, team_name, team_code):
    club = (club_name or "").lower()
    code = (team_code or "").upper()
    name = team_name or ""
    return (
        club.startswith("orlando gold")
        or "OGOLD" in code
        or name.startswith("Orlando Gold ")
    )
    # A bare "OG " team name is not enough on its own: another club could use
    # those letters. OG-branded teams like "OG JAX 18 Black" are caught by the
    # club name and the OGOLD team code.


def short_name(team_name):
    name = team_name or ""
    if name.startswith("OG "):
        return name
    for prefix in ("Orlando Gold ", "OGVBC "):
        if name.startswith(prefix):
            return "OG " + name[len(prefix):]
    return name


def weighted_length(text):
    total = 0
    for ch in text:
        c = ord(ch)
        if (c <= 0x10FF or 0x2000 <= c <= 0x200D or 0x2010 <= c <= 0x201F
                or 0x2032 <= c <= 0x2037):
            total += 1
        else:
            total += 2
    return total


def evaluate(match, og_ids):
    """Return (decision, reason, details). decision is 'win' or 'skip'."""
    a_id, b_id = match.get("team_a_id"), match.get("team_b_id")
    a_og, b_og = a_id in og_ids, b_id in og_ids
    if not (a_og or b_og):
        return "skip", "not_og", {}
    winner = match.get("winner_id")
    if not match.get("finished_ms") or not winner:
        return "skip", "unfinished", {}
    if a_og and b_og:
        return "skip", "og_vs_og", {}
    if match.get("forfeit"):
        return "skip", "possible_forfeit", {"why": "source marks it a forfeit"}
    og_is_a = a_og
    og_id = a_id if og_is_a else b_id
    if winner != og_id and winner in (a_id, b_id):
        return "skip", "og_lost", {}
    sets = match.get("sets") or []
    if not sets:
        return "skip", "no_sets", {}
    if any(s is None for s in sets):
        return "skip", "possible_forfeit", {"why": "unparseable set"}
    oriented = [(s[0], s[1]) if og_is_a else (s[1], s[0]) for s in sets]
    if all(min(x, y) == 0 for x, y in oriented):
        return "skip", "possible_forfeit", {"why": "loser scored 0 in every set"}
    og_sets = sum(1 for x, y in oriented if x > y)
    opp_sets = sum(1 for x, y in oriented if y > x)
    if winner != og_id or og_sets <= opp_sets:
        return "skip", "inconsistent", {"og_sets": og_sets, "opp_sets": opp_sets}
    details = {
        # Collapse stray spaces from the results sites ("JJVA  Boys 18 Teal").
        "og_name": " ".join(short_name(match["team_a_name"] if og_is_a else match["team_b_name"]).split()),
        "opp_name": " ".join((match["team_b_name"] if og_is_a else match["team_a_name"]).split()),
        "scores": ["%d-%d" % s for s in oriented],
        "og_sets": og_sets,
        "opp_sets": opp_sets,
    }
    return "win", "win", details


def _fmt(template, og, opp, scores, suffix):
    text = template.format(og=og, opp=opp, scores=", ".join(scores))
    return text + ("\n" + suffix if suffix else "")


def build_tweet(og, opp, scores, index, suffix=None):
    """Pick template `index` (mod count); fall back to other templates, then no
    suffix, then a truncated opponent name. Result is always <= 280 weighted."""
    if suffix is None:
        suffix = os.environ.get("TWEET_SUFFIX", "")
    n = len(TEMPLATES)
    for sfx in ([suffix, ""] if suffix else [""]):
        for k in range(n):
            text = _fmt(TEMPLATES[(index + k) % n], og, opp, scores, sfx)
            if weighted_length(text) <= MAX_WEIGHT:
                return text
    template = TEMPLATES[index % n]
    name = opp
    while name:
        name = name[:-1]
        text = _fmt(template, og, name.rstrip() + "…", scores, "")
        if weighted_length(text) <= MAX_WEIGHT:
            return text
    # Absurd inputs (e.g. huge og/scores): hard cut as a last resort.
    text = _fmt(template, og, "…", scores, "")
    while weighted_length(text) > MAX_WEIGHT:
        text = text[:-1]
    return text
