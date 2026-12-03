"""Advanced Event Systems (AES) adapter (read-only, no auth, no special headers).

Everything is a plain GET against the public results site. The site is an SPA,
so a wrong path returns the HTML shell with HTTP 200 instead of a 404. We treat
non-JSON answers as errors. Endpoints (RESULTS = https://results.advancedeventsystems.com):

- GET RESULTS/api/event/{key}
    Key, EventId, Name, StartDate, EndDate, Location, IsOver, Clubs[{ClubId,Name}]
- GET RESULTS/api/event/{key}/utilizeddates
    [{DateTime:"2026-07-03T00:00:00", IsCurrent}] the days that actually have play.
- GET RESULTS/odata/{key}/standings(dId=null,cId=null,tIds=[])
    {"value":[{TeamId,TeamName,TeamCode,Club{ClubId,Name},Division{DivisionId,Name}}]}
    with no division or club filter this is every team in the event in ONE call
    (about 800 teams, no paging).
- GET RESULTS/api/event/{key}/division/{divisionId}/team/{teamId}/schedule/past
- GET RESULTS/api/event/{key}/division/{divisionId}/team/{teamId}/schedule/current
    past: [{Match, Play, PlayType}]. current: [{Play, PlayType, Matches[]}] for the
    play (pool or bracket) the team is in right now. A finished match can show up in
    both, so we merge both and dedupe. An empty reply (HTTP 204) means no matches.
- GET https://www.advancedeventsystems.com/api/landing/events?$filter=eventSchedulerKey eq '{key}'
    Only used to read the event's state so we can guess a timezone. Best effort.

Match fields (all PascalCase): FirstTeamId/Name, SecondTeamId/Name, MatchId,
TypeOfOutcome (0 undecided, 1 first won, 2 second won, 3 tie, 4 first forfeited,
5 second forfeited), HasScores, Sets[{FirstTeamScore, SecondTeamScore, ScoreText}],
ScheduledStartDateTime, ScheduledEndDateTime.

Things that bite:
- ScoreText is the WINNER'S score first ("25-13" even when the first team scored 13).
  Always use FirstTeamScore/SecondTeamScore, which are in team order.
- An unplayed third set comes back with null scores. We drop those.
- MatchId values are negative integers. They are stable and unique within an event
  (checked across a 4-day national event); we still guard against a collision.
- Times are local wall-clock with no zone ("2026-07-03T08:30:00" is 8:30 AM at the
  venue). AES gives no zone, so the event timezone is guessed from the venue state
  (see STATE_TZ) and defaults to America/New_York.
- AES has no "finished at" time. finished_ms is the end of the match's scheduled
  slot, which is within a few minutes to an hour of reality. It is None unless the
  match has a decided outcome.
- Team ids and match ids are only meaningful inside one event; the state key uses
  event_key "aes:<key>" so they can never collide with OTTO ids.
"""
import datetime as dt
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from . import logic

RESULTS = "https://results.advancedeventsystems.com"
LANDING_URL = "https://www.advancedeventsystems.com/api/landing/events"
USER_AGENT = "Mozilla/5.0 (compatible; OGVBC-results-bot)"
TIMEOUT = 30
TRIES = 3
DEFAULT_TZ = "America/New_York"
KEY_PREFIX = "aes:"

STATE_TZ = {}
for _states, _tz in (
    ("CT DE DC FL GA ME MD MA MI NH NJ NY NC OH PA RI SC VT VA WV IN KY", "America/New_York"),
    ("AL AR IL IA KS LA MN MS MO NE ND OK SD TN TX WI", "America/Chicago"),
    ("CO ID MT NM UT WY", "America/Denver"),
    ("AZ", "America/Phoenix"),
    ("CA NV OR WA", "America/Los_Angeles"),
    ("AK", "America/Anchorage"),
    ("HI", "Pacific/Honolulu"),
):
    for _s in _states.split():
        STATE_TZ[_s] = _tz

# TypeOfOutcome values
UNDECIDED, FIRST_WON, SECOND_WON, TIE, FIRST_FORFEIT, SECOND_FORFEIT = range(6)


class AesError(Exception):
    pass


class AesNotFound(AesError):
    """HTTP 404 or an HTML shell instead of JSON: the key/route has nothing behind it."""


def parse_key(value):
    """Accept a bare event key or a results URL; return the bare key."""
    text = (value or "").strip()
    if not text:
        raise AesError("empty AES event key")
    m = re.search(r"/event/([^/?#\s]+)", text)
    if m:
        return urllib.parse.unquote(m.group(1))
    if re.match(r"^[A-Za-z0-9_=-]+$", text):
        return text
    raise AesError("could not find an event key in %r" % value)


def _get(url):
    """GET and parse JSON. HTTP 204 / empty body -> []."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    last = None
    for attempt in range(TRIES):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                body = resp.read().decode("utf-8")
            if not body.strip():
                return []
            try:
                return json.loads(body)
            except ValueError:
                # The SPA shell comes back as HTML for unknown routes. Not transient.
                raise AesNotFound("non-JSON answer from %s (wrong key or route?)" % url)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            if 400 <= exc.code < 500 and exc.code != 429:
                raise (AesNotFound if exc.code == 404 else AesError)(
                    "HTTP %s (not retrying) for %s: %s" % (exc.code, url, detail))
            last = "HTTP %s %s" % (exc.code, detail)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
        if attempt < TRIES - 1:
            time.sleep(2 ** attempt)
    raise AesError("request failed after %d tries: %s" % (TRIES, last))


def _guess_timezone(key):
    """Venue state from the AES landing API -> IANA zone. Falls back to Eastern."""
    try:
        q = urllib.parse.urlencode({"$filter": "eventSchedulerKey eq '%s'" % key.replace("'", "''")})
        items = _get(LANDING_URL + "?" + q).get("value") or []
        state = (((items[0].get("address") or {}).get("state") or {}).get("abbreviation") or "").upper()
        return STATE_TZ.get(state, DEFAULT_TZ)
    except (AesError, AttributeError, IndexError, KeyError, TypeError):
        return DEFAULT_TZ


def _landing_id(value):
    """An AES event *number*, the one on advancedeventsystems.com/events/<number>,
    given bare or as that URL. None if the value isn't one."""
    text = (value or "").strip()
    if re.fullmatch(r"\d+", text):
        return int(text)
    m = re.search(r"advancedeventsystems\.com/events/(\d+)", text)
    return int(m.group(1)) if m else None


def _key_from_landing_id(event_id):
    """Look up the results key for an AES event number. Until AES posts the
    schedule the key is empty, which counts as not published yet."""
    q = urllib.parse.urlencode({"$filter": "eventId eq %d" % event_id})
    items = (_get(LANDING_URL + "?" + q) or {}).get("value") or []
    if not items:
        raise logic.NotPublished("AES event %s" % event_id)
    key = items[0].get("eventSchedulerKey")
    if not key:
        raise logic.NotPublished(items[0].get("name") or "AES event %s" % event_id)
    return key


def get_event(key_or_url):
    """Return {key, aes_key, label, name, timezone, days, date_start, date_end}.

    event["key"] is "aes:<key>" (used for state keys); event["aes_key"] is the bare key
    used in AES URLs. Timezone is guessed from the venue state, default America/New_York.
    """
    landing = _landing_id(key_or_url)
    key = _key_from_landing_id(landing) if landing is not None else parse_key(key_or_url)
    try:
        data = _get("%s/api/event/%s" % (RESULTS, key))
    except AesNotFound:
        data = None
    if not isinstance(data, dict) or not data.get("Key"):
        raise logic.NotPublished("AES event %s" % key)
    try:
        days = [d["DateTime"][:10] for d in _get("%s/api/event/%s/utilizeddates" % (RESULTS, key))]
    except AesNotFound:
        days = []
    except (KeyError, TypeError):
        days = []
    if not days:
        # No day has any play scheduled: the schedule isn't posted yet.
        raise logic.NotPublished(data.get("Name") or "AES event %s" % key)
    return {
        "key": KEY_PREFIX + key,
        "aes_key": key,
        "label": "aes %s" % key,
        "name": data.get("Name") or "",
        "timezone": _guess_timezone(key),
        "days": sorted(set(days)),
        "date_start": (data.get("StartDate") or "")[:10] or None,
        "date_end": (data.get("EndDate") or "")[:10] or None,
    }


def get_teams(event):
    """Return {team_id: {team_id, team_name, team_code, club_name, division_name, division_id}}
    for EVERY team in the event, in one call. logic.is_og_team decides who is OG."""
    key = event["aes_key"]
    url = "%s/odata/%s/standings(dId=null,cId=null,tIds=[])" % (RESULTS, key)
    teams = {}
    while url:
        data = _get(url)
        for t in data.get("value") or []:
            club = t.get("Club") or {}
            div = t.get("Division") or {}
            teams[str(t["TeamId"])] = {
                "team_id": str(t["TeamId"]),
                "team_name": t.get("TeamName") or "",
                "team_code": t.get("TeamCode") or "",
                "club_name": club.get("Name") or "",
                "division_name": div.get("Name") or "",
                "division_id": div.get("DivisionId"),
            }
        url = data.get("@odata.nextLink")
    return teams


def _wallclock_to_epoch_ms(text, tz):
    """'2026-07-03T08:30:00' (venue wall-clock, no zone) -> true epoch ms."""
    if not text:
        return None
    try:
        naive = dt.datetime.fromisoformat(text.split(".")[0])
    except ValueError:
        return None
    return int(naive.replace(tzinfo=tz).timestamp() * 1000)


def normalize_match(raw, play, event_key, division_name, tz):
    """Turn one AES Match (+ its Play) into the shared match dict. See otto.normalize_match."""
    a_id = str(raw["FirstTeamId"]) if raw.get("FirstTeamId") is not None else None
    b_id = str(raw["SecondTeamId"]) if raw.get("SecondTeamId") is not None else None
    sets = []
    for s in raw.get("Sets") or []:
        a, b = s.get("FirstTeamScore"), s.get("SecondTeamScore")
        if a is None or b is None:
            continue  # unplayed set
        sets.append((int(a), int(b)))

    outcome = raw.get("TypeOfOutcome")
    winner = None
    if outcome in (FIRST_WON, SECOND_FORFEIT):
        winner = a_id
    elif outcome in (SECOND_WON, FIRST_FORFEIT):
        winner = b_id
    elif outcome is None:
        winner = a_id if raw.get("FirstTeamWon") else b_id if raw.get("SecondTeamWon") else None

    finished_ms = None
    if winner:
        finished_ms = (_wallclock_to_epoch_ms(raw.get("ScheduledEndDateTime"), tz)
                       or _wallclock_to_epoch_ms(raw.get("ScheduledStartDateTime"), tz))

    play = play or {}
    name = " ".join(p for p in (play.get("CompleteShortName") or play.get("ShortName"),
                                raw.get("MatchShortName")) if p)
    return {
        "source": "aes",
        "event_key": str(event_key),
        "match_id": str(raw["MatchId"]),
        "team_a_id": a_id,
        "team_a_name": raw.get("FirstTeamName") or "",
        "team_b_id": b_id,
        "team_b_name": raw.get("SecondTeamName") or "",
        "sets": sets,
        "winner_id": winner,
        "finished_ms": finished_ms,
        "division": division_name or "",
        "match_name": name or raw.get("MatchFullName") or "",
        # AES says outright when a match was a forfeit; logic.evaluate skips these
        # no matter what placeholder scores were entered.
        "forfeit": outcome in (FIRST_FORFEIT, SECOND_FORFEIT),
    }


def _entries(schedule):
    """Yield (match, play) from either a /past or a /current reply."""
    for item in schedule or []:
        if item.get("Match"):
            yield item["Match"], item.get("Play")
        for m in item.get("Matches") or []:
            yield m, item.get("Play")


def get_matches(event, teams):
    """Past + current schedule for every OG team (2 calls per team), deduped by match.

    Only OG teams are queried (logic.is_og_team); opponent names come from the match data.
    A match seen from both teams' schedules, or from both past and current, appears once.
    """
    tz = ZoneInfo(event["timezone"])
    key = event["aes_key"]
    out = {}
    pairs = {}
    for tid in sorted(teams):
        t = teams[tid]
        if not logic.is_og_team(t["club_name"], t["team_name"], t["team_code"]):
            continue
        if t.get("division_id") is None:
            continue
        for kind in ("past", "current"):
            sched = _get("%s/api/event/%s/division/%s/team/%s/schedule/%s" % (
                RESULTS, key, t["division_id"], tid, kind))
            for raw, play in _entries(sched):
                m = normalize_match(raw, play, event["key"], t["division_name"], tz)
                pair = frozenset((m["team_a_id"], m["team_b_id"]))
                mid = m["match_id"]
                if mid in pairs and pairs[mid] != pair:
                    # Same id, different teams: never merge two distinct matches.
                    mid = "%s-%s-%s" % (mid, m["team_a_id"], m["team_b_id"])
                    m["match_id"] = mid
                pairs.setdefault(mid, pair)
                # Keep the copy that has a result if the same match shows up twice
                # (e.g. still undecided in one schedule, decided in another).
                if mid not in out or (not out[mid]["winner_id"] and m["winner_id"]):
                    out[mid] = m
    return list(out.values())
