import datetime as dt
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from ogbot import aes, logic, otto

EDT = ZoneInfo("America/New_York")
OG, OPP = "150671", "208188"


def match(mid=-57197, first=(OG, "Orlando Gold 16 Black"), second=(OPP, "A'o a Koa Volleyball 16B"),
          sets=((25, 19), (11, 25), (16, 14)), outcome=1, start="2026-07-03T08:30:00",
          end="2026-07-03T09:29:59"):
    return {
        "FirstTeamId": int(first[0]), "FirstTeamName": first[1],
        "SecondTeamId": int(second[0]), "SecondTeamName": second[1],
        "MatchFullName": "Match 2", "MatchShortName": "M2", "HasScores": True,
        "Sets": [{"FirstTeamScore": a, "SecondTeamScore": b,
                  # ScoreText is winner-first in the real API. Must be ignored.
                  "ScoreText": "" if a is None else "%s-%s" % (max(a, b), min(a, b))}
                 for a, b in sets],
        "TypeOfOutcome": outcome, "MatchId": mid,
        "ScheduledStartDateTime": start, "ScheduledEndDateTime": end,
    }


PLAY = {"Type": 0, "PlayId": -57184, "CompleteShortName": "R1P21"}


def norm(raw, play=PLAY, tz=EDT):
    return aes.normalize_match(raw, play, "aes:KEY", "16 Premier", tz)


class ParseKey(unittest.TestCase):
    def test_bare_key(self):
        self.assertEqual(aes.parse_key("PTAwMDAwNDUwMzI90"), "PTAwMDAwNDUwMzI90")

    def test_urls(self):
        base = "https://results.advancedeventsystems.com/event/PTAwMDAwNDUwMzI90"
        for url in (base, base + "/", base + "/divisions", base + "/divisions/215002/teams/1?x=1#y"):
            self.assertEqual(aes.parse_key(url), "PTAwMDAwNDUwMzI90")

    def test_whitespace_and_junk(self):
        self.assertEqual(aes.parse_key("  PTAw90 \n"), "PTAw90")
        with self.assertRaises(aes.AesError):
            aes.parse_key("")
        with self.assertRaises(aes.AesError):
            aes.parse_key("not a key!")


class Normalize(unittest.TestCase):
    def test_sets_are_team_ordered_not_score_text(self):
        self.assertEqual(norm(match())["sets"], [(25, 19), (11, 25), (16, 14)])

    def test_winner_first_team(self):
        m = norm(match(outcome=1))
        self.assertEqual((m["team_a_id"], m["team_b_id"], m["winner_id"]), (OG, OPP, OG))

    def test_winner_second_team_and_orientation_through_logic(self):
        raw = match(first=(OPP, "A'o a Koa Volleyball 16B"), second=(OG, "Orlando Gold 16 Black"),
                    sets=((13, 25), (21, 25), (None, None)), outcome=2)
        m = norm(raw)
        self.assertEqual(m["sets"], [(13, 25), (21, 25)])  # unplayed 3rd set dropped
        self.assertEqual(m["winner_id"], OG)
        d, _, det = logic.evaluate(m, {OG})
        self.assertEqual(d, "win")
        self.assertEqual(det["scores"], ["25-13", "25-21"])
        self.assertEqual(det["og_name"], "OG 16 Black")

    def test_unfinished(self):
        m = norm(match(sets=(), outcome=0))
        self.assertIsNone(m["winner_id"])
        self.assertIsNone(m["finished_ms"])
        self.assertEqual(logic.evaluate(m, {OG})[1], "unfinished")

    def test_forfeit_outcomes(self):
        m = norm(match(sets=((0, 25), (0, 25), (None, None)), outcome=4))  # first team forfeited
        self.assertEqual(m["winner_id"], OPP)
        m = norm(match(sets=((15, 0),), outcome=5))  # second team forfeited
        self.assertEqual(m["winner_id"], OG)
        self.assertEqual(logic.evaluate(m, {OG})[1], "possible_forfeit")

    def test_tie_has_no_winner(self):
        self.assertIsNone(norm(match(sets=((0, 0),), outcome=3))["winner_id"])

    def test_time_conversion_is_venue_wallclock(self):
        m = norm(match(end="2026-07-03T09:29:59"))
        # 9:29:59 AM EDT == 13:29:59 UTC
        expected = dt.datetime(2026, 7, 3, 13, 29, 59, tzinfo=dt.timezone.utc).timestamp() * 1000
        self.assertEqual(m["finished_ms"], int(expected))

    def test_time_conversion_other_zone(self):
        chi = ZoneInfo("America/Chicago")
        a = norm(match(end="2026-01-10T12:00:00"), tz=chi)["finished_ms"]
        b = norm(match(end="2026-01-10T12:00:00"), tz=EDT)["finished_ms"]
        self.assertEqual(a - b, 3600 * 1000)  # Central is an hour behind Eastern

    def test_ids_and_names(self):
        m = norm(match())
        self.assertEqual(m["source"], "aes")
        self.assertEqual(m["event_key"], "aes:KEY")
        self.assertEqual(m["match_id"], "-57197")
        self.assertEqual(m["match_name"], "R1P21 M2")
        self.assertEqual(m["division"], "16 Premier")
        self.assertEqual(m["team_b_name"], "A'o a Koa Volleyball 16B")


def team(tid, name, club, code, did=1, div="16 Premier"):
    return {"team_id": str(tid), "team_name": name, "team_code": code, "club_name": club,
            "division_name": div, "division_id": did}


class GetMatches(unittest.TestCase):
    EVENT = {"key": "aes:KEY", "aes_key": "KEY", "timezone": "America/New_York"}

    def run_get(self, schedules):
        calls = []

        def fake_get(url):
            calls.append(url)
            for suffix, value in schedules.items():
                if url.endswith(suffix):
                    return value
            return []

        teams = {
            "1": team(1, "Orlando Gold 16 Black", "Orlando Gold", "b16ogold1fl"),
            "2": team(2, "Orlando Gold 16 Gold", "Orlando Gold", "b16ogold2fl"),
            "9": team(9, "Other 16", "Other Club", "b16other1fl"),
        }
        with mock.patch.object(aes, "_get", fake_get):
            return aes.get_matches(self.EVENT, teams), calls

    def test_dedupes_across_teams_and_past_current_and_skips_non_og(self):
        og_vs_og = match(mid=-5, first=("1", "Orlando Gold 16 Black"), second=("2", "Orlando Gold 16 Gold"),
                         sets=((25, 20), (25, 20)))
        win = match(mid=-6, first=("1", "Orlando Gold 16 Black"), second=("9", "Other 16"),
                    sets=((25, 20), (25, 20)))
        past = [{"Match": og_vs_og, "Play": PLAY, "PlayType": 0}, {"Match": win, "Play": PLAY, "PlayType": 0}]
        current = [{"Play": PLAY, "PlayType": 1, "Matches": [win]}]
        matches, calls = self.run_get({
            "/team/1/schedule/past": past, "/team/1/schedule/current": current,
            "/team/2/schedule/past": [{"Match": og_vs_og, "Play": PLAY, "PlayType": 0}],
        })
        self.assertEqual(sorted(m["match_id"] for m in matches), ["-5", "-6"])
        self.assertEqual(len(calls), 4)  # 2 OG teams x (past, current); team 9 never queried
        self.assertFalse(any("/team/9/" in c for c in calls))
        decisions = sorted(logic.evaluate(m, {"1", "2"})[1] for m in matches)
        self.assertEqual(decisions, ["og_vs_og", "win"])

    def test_same_id_different_teams_is_not_merged(self):
        a = match(mid=-7, first=("1", "Orlando Gold 16 Black"), second=("9", "Other 16"))
        b = match(mid=-7, first=("2", "Orlando Gold 16 Gold"), second=("9", "Other 16"))
        matches, _ = self.run_get({
            "/team/1/schedule/past": [{"Match": a, "Play": PLAY}],
            "/team/2/schedule/past": [{"Match": b, "Play": PLAY}],
        })
        self.assertEqual(len({m["match_id"] for m in matches}), 2)


class GetEvent(unittest.TestCase):
    def fake(self, days, tx=True):
        replies = {
            "/api/event/KEY": {"Key": "KEY", "Name": "Test Open", "StartDate": "2026-07-03T00:00:00",
                               "EndDate": "2026-07-04T23:59:59.9999999"},
            "/api/event/KEY/utilizeddates": [{"DateTime": d + "T00:00:00"} for d in days],
        }

        def fake_get(url):
            for suffix, v in replies.items():
                if url.endswith(suffix):
                    return v
            return {"value": [{"address": {"state": {"abbreviation": "TX"}}}]}
        return fake_get

    def test_event_shape(self):
        with mock.patch.object(aes, "_get", self.fake(["2026-07-03", "2026-07-04"])):
            ev = aes.get_event("https://results.advancedeventsystems.com/event/KEY/divisions")
        self.assertEqual(ev["key"], "aes:KEY")
        self.assertEqual(ev["aes_key"], "KEY")
        self.assertEqual(ev["days"], ["2026-07-03", "2026-07-04"])
        self.assertEqual(ev["timezone"], "America/Chicago")
        self.assertEqual(ev["name"], "Test Open")

    def test_no_schedule_yet_is_not_published(self):
        with mock.patch.object(aes, "_get", self.fake([])):
            with self.assertRaises(logic.NotPublished) as cm:
                aes.get_event("KEY")
        self.assertIn("Test Open", str(cm.exception))

    def test_unknown_event_is_not_published(self):
        def fake_get(url):
            raise aes.AesNotFound("404")
        with mock.patch.object(aes, "_get", fake_get):
            with self.assertRaises(logic.NotPublished):
                aes.get_event("KEY")

    def test_state_timezones(self):
        self.assertEqual(aes.STATE_TZ["FL"], "America/New_York")
        self.assertEqual(aes.STATE_TZ["TX"], "America/Chicago")
        self.assertEqual(aes.STATE_TZ["CA"], "America/Los_Angeles")


class LandingNumber(unittest.TestCase):
    def test_recognizes_numbers_and_event_urls(self):
        self.assertEqual(aes._landing_id("45303"), 45303)
        self.assertEqual(aes._landing_id("https://www.advancedeventsystems.com/events/45303"), 45303)
        self.assertIsNone(aes._landing_id("PTAwMDAwNDUwMzI90"))
        self.assertIsNone(aes._landing_id("https://results.advancedeventsystems.com/event/PTAwMDAwNDUwMzI90"))

    def test_schedule_not_posted_is_not_published(self):
        reply = {"value": [{"eventId": 45303, "name": "2026 Boys Winter Invitational", "eventSchedulerKey": None}]}
        with mock.patch.object(aes, "_get", return_value=reply):
            with self.assertRaises(logic.NotPublished) as cm:
                aes.get_event("45303")
        self.assertEqual(str(cm.exception), "2026 Boys Winter Invitational")

    def test_number_resolves_to_key(self):
        def fake_get(url):
            if "landing/events" in url and "eventId" in url:
                return {"value": [{"eventId": 1, "name": "X", "eventSchedulerKey": "KEY"}]}
            if url.endswith("/api/event/KEY"):
                return {"Key": "KEY", "Name": "Test Open"}
            if url.endswith("/api/event/KEY/utilizeddates"):
                return [{"DateTime": "2026-07-03T00:00:00"}]
            return {"value": [{"address": {"state": {"abbreviation": "FL"}}}]}
        with mock.patch.object(aes, "_get", fake_get):
            ev = aes.get_event("1")
        self.assertEqual(ev["aes_key"], "KEY")


class OttoNotPublished(unittest.TestCase):
    def test_null_esw_id(self):
        reply = {"data": {"eswId": None, "longName": "2026 JVA The Reckoning", "schedulePublished": False}}
        with mock.patch.object(otto, "_get", return_value=reply), \
                mock.patch.object(otto, "gql", side_effect=AssertionError("must not call GraphQL")):
            with self.assertRaises(logic.NotPublished) as cm:
                otto.get_event("27412")
        self.assertEqual(str(cm.exception), "2026 JVA The Reckoning")


if __name__ == "__main__":
    unittest.main()
