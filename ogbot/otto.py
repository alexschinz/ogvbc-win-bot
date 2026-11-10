"""OTTO Event adapter (read-only, no auth).

Endpoints
- Dashboard API: GET https://dashboard-api.use1.ottoevent.ai/public/events/{ottoId}
  gives the event name, the ESW id used by the results GraphQL, and the timezone.
- Results GraphQL: POST https://events.ottoevent.ai/api/esw/graphql

Matches come from dayRangeMatches, one call per event day. Notes learned the
hard way:
- A call returns only the FIRST day of the requested range, so the range for
  a day D is after=D, before=D+1 (after=D, before=D returns nothing).
- Page size for paginatedClubs maxes out at 20.
"""
import datetime as dt
from zoneinfo import ZoneInfo
import json
import time
import urllib.error
import urllib.request

from .logic import NotPublished

DASHBOARD_URL = "https://dashboard-api.use1.ottoevent.ai/public/events/{}"
GRAPHQL_URL = "https://events.ottoevent.ai/api/esw/graphql"
USER_AGENT = "Mozilla/5.0 (compatible; OGVBC-results-bot)"
TIMEOUT = 30
TRIES = 3

DAYS_QUERY = "query($esw:ID!){ event(id:$esw){ days } }"

CLUBS_QUERY = """query($esw:ID!,$p:Float!){
 paginatedClubs(eventKey:$esw,page:$p,pageSize:20){
  items{roster_club_id club_name state
   teams{team_id team_name team_code division_id division_name master_team_id club_id}}
  page_info{page_count}}}"""

MATCHES_QUERY = """query($esw:ID!,$after:String!,$before:String!){
 dayRangeMatches(eventKey:$esw, after:$after, before:$before){
  items{team_id opponent_id match_id match_name division_id division_name
   secs_start secs_finished
   results{sets winner_team{scores roster_team_id}}
   external{team_display_name opponent_display_name}}}}"""


class OttoError(Exception):
    pass


def _request(req):
    last = None
    for attempt in range(TRIES):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            if 400 <= exc.code < 500 and exc.code != 429:
                raise OttoError("HTTP %s (not retrying): %s" % (exc.code, detail))
            last = "HTTP %s %s" % (exc.code, detail)
            if attempt < TRIES - 1:
                time.sleep(2 ** attempt)
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            last = exc
            if attempt < TRIES - 1:
                time.sleep(2 ** attempt)
    raise OttoError("request failed after %d tries: %s" % (TRIES, last))


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    return _request(req)


def gql(query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL, data=body, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    out = _request(req)
    if out.get("errors"):
        raise OttoError("GraphQL error: %s" % json.dumps(out["errors"])[:500])
    return out["data"]


def get_event(otto_id):
    """Return {key, label, otto_id, esw_id, name, timezone, days, date_start, date_end}.

    key is the ESW id (what state keys use); label is the printable description."""
    data = _get(DASHBOARD_URL.format(otto_id))["data"]
    esw = data.get("eswId")
    if not esw:
        # Event page exists but results aren't published yet (eswId is null).
        raise NotPublished(data.get("longName") or "OTTO event %s" % otto_id)
    days = gql(DAYS_QUERY, {"esw": esw})["event"]["days"] or []
    return {
        "key": esw,
        "label": "otto %s, esw %s" % (otto_id, esw),
        "otto_id": str(otto_id),
        "esw_id": esw,
        "name": data.get("longName") or "",
        "timezone": data.get("timezone") or "America/New_York",
        "days": list(days),
        "date_start": data.get("dateStart"),
        "date_end": data.get("dateEnd"),
    }


def get_teams(event):
    """Return {team_id: {team_id, team_name, team_code, club_name, division_name}}."""
    esw_id = event["esw_id"]
    teams = {}
    page = 1
    while True:
        data = gql(CLUBS_QUERY, {"esw": esw_id, "p": page})["paginatedClubs"]
        for club in data["items"]:
            for t in club.get("teams") or []:
                teams[str(t["team_id"])] = {
                    "team_id": str(t["team_id"]),
                    "team_name": t.get("team_name") or "",
                    "team_code": t.get("team_code") or "",
                    "club_name": club.get("club_name") or "",
                    "division_name": t.get("division_name") or "",
                }
        if page >= (data.get("page_info") or {}).get("page_count", 1):
            break
        page += 1
    return teams


def _parse_set(s):
    """'25-22' -> (25, 22); anything else -> None."""
    try:
        a, b = str(s).strip().split("-")
        return (int(a), int(b))
    except (ValueError, AttributeError):
        return None


def _wallclock_to_epoch_ms(ms, tz):
    """OTTO/ESW stores times as local wall-clock values encoded as if they were
    UTC (first matches show 08:00 'UTC' for an 8am Eastern start). Reinterpret
    them in the event timezone and return true epoch milliseconds."""
    if ms is None or tz is None:
        return ms
    naive = dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=int(ms))
    return int(naive.replace(tzinfo=tz).timestamp() * 1000)


def normalize_match(raw, event_key, teams, tz=None):
    ext = raw.get("external") or {}
    a_id = str(raw["team_id"]) if raw.get("team_id") is not None else None
    b_id = str(raw["opponent_id"]) if raw.get("opponent_id") is not None else None
    results = raw.get("results") or {}
    winner = (results.get("winner_team") or {}).get("roster_team_id")
    sets = [_parse_set(s) for s in (results.get("sets") or [])]
    return {
        "source": "otto",
        "event_key": str(event_key),
        "match_id": raw["match_id"],
        "team_a_id": a_id,
        "team_a_name": (teams.get(a_id) or {}).get("team_name") or ext.get("team_display_name") or "",
        "team_b_id": b_id,
        "team_b_name": (teams.get(b_id) or {}).get("team_name") or ext.get("opponent_display_name") or "",
        "sets": sets,
        "winner_id": str(winner) if winner is not None else None,
        "finished_ms": _wallclock_to_epoch_ms(raw.get("secs_finished"), tz),
        "division": raw.get("division_name") or "",
        "match_name": raw.get("match_name") or "",
    }


def _next_day(day):
    d = dt.date.fromisoformat(day)
    return (d + dt.timedelta(days=1)).isoformat()


def get_matches(event, teams):
    """One dayRangeMatches call per event day. Deduped by match_id."""
    tz = ZoneInfo(event["timezone"])
    seen = {}
    for day in event["days"]:
        data = gql(MATCHES_QUERY, {"esw": event["esw_id"], "after": day, "before": _next_day(day)})
        for raw in data["dayRangeMatches"]["items"]:
            if raw["match_id"] not in seen:
                seen[raw["match_id"]] = normalize_match(raw, event["esw_id"], teams, tz)
    return list(seen.values())
