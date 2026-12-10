import os
import unittest

from ogbot import logic

OG1, OG2, OPP = "1", "2", "9"
OG_IDS = {OG1, OG2}


def match(a=OG1, b=OPP, sets=None, winner=OG1, finished=1763221984000,
          a_name="Orlando Gold 16 Black", b_name="Some Club 16"):
    return {
        "source": "otto", "event_key": "esw", "match_id": "m1",
        "team_a_id": a, "team_a_name": a_name, "team_b_id": b, "team_b_name": b_name,
        "sets": [(25, 22), (25, 17)] if sets is None else sets,
        "winner_id": winner, "finished_ms": finished, "division": "16U",
    }


class OgDetection(unittest.TestCase):
    def test_orlando_gold(self):
        self.assertTrue(logic.is_og_team("Orlando Gold VBC INC.", "Orlando Gold 16 Black", "B16OGOLD1FL"))

    def test_og_jax(self):
        self.assertTrue(logic.is_og_team("Orlando Gold VBC INC.", "OG JAX 18 Black", "B18OGOLD4FL"))
        self.assertFalse(logic.is_og_team("Other Club", "OG Elite 16", "X"))

    def test_golden_bulls_not_og(self):
        self.assertFalse(logic.is_og_team("Golden Bulls Volleyball Club", "GBVC 18 1", "B18125451XX"))

    def test_orlando_zone_not_og(self):
        self.assertFalse(logic.is_og_team("Orlando Zone Performance", "OZP 16", "B16OZP1FL"))

    def test_no_loose_substring(self):
        self.assertFalse(logic.is_og_team("Dog Club", "Frog 14", "B14DOG1FL"))
        self.assertFalse(logic.is_og_team("Club", "OGDEN 14", ""))

    def test_short_name(self):
        self.assertEqual(logic.short_name("Orlando Gold 16 Black"), "OG 16 Black")
        self.assertEqual(logic.short_name("OG JAX 18 Black"), "OG JAX 18 Black")
        self.assertEqual(logic.short_name("OGVBC JAX 18 Black"), "OG JAX 18 Black")


class Evaluate(unittest.TestCase):
    def test_real_three_set_win(self):
        d, r, det = logic.evaluate(match(sets=[(25, 20), (22, 25), (15, 11)]), OG_IDS)
        self.assertEqual((d, r), ("win", "win"))
        self.assertEqual(det["scores"], ["25-20", "22-25", "15-11"])
        self.assertEqual(det["og_name"], "OG 16 Black")

    def test_orientation_when_og_is_opponent(self):
        m = match(a=OPP, b=OG1, sets=[(17, 25), (22, 25)], winner=OG1,
                  a_name="Some Club 16", b_name="Orlando Gold 16 Black")
        d, r, det = logic.evaluate(m, OG_IDS)
        self.assertEqual(d, "win")
        self.assertEqual(det["scores"], ["25-17", "25-22"])
        self.assertEqual(det["opp_name"], "Some Club 16")

    def test_extra_spaces_in_names_collapsed(self):
        d, r, det = logic.evaluate(match(b_name="JJVA  Boys 18 Teal "), OG_IDS)
        self.assertEqual(det["opp_name"], "JJVA Boys 18 Teal")

    def test_not_og(self):
        self.assertEqual(logic.evaluate(match(a="7", b="8", winner="7"), OG_IDS)[1], "not_og")

    def test_og_lost(self):
        m = match(sets=[(20, 25), (18, 25)], winner=OPP)
        self.assertEqual(logic.evaluate(m, OG_IDS)[1], "og_lost")

    def test_og_vs_og(self):
        m = match(a=OG1, b=OG2, winner=OG1)
        self.assertEqual(logic.evaluate(m, OG_IDS)[1], "og_vs_og")

    def test_unfinished(self):
        self.assertEqual(logic.evaluate(match(finished=None), OG_IDS)[1], "unfinished")
        self.assertEqual(logic.evaluate(match(winner=None), OG_IDS)[1], "unfinished")

    def test_no_sets(self):
        self.assertEqual(logic.evaluate(match(sets=[]), OG_IDS)[1], "no_sets")

    def test_possible_forfeit(self):
        self.assertEqual(logic.evaluate(match(sets=[(25, 0), (25, 0)]), OG_IDS)[1], "possible_forfeit")
        self.assertEqual(logic.evaluate(match(sets=[(25, 20), None]), OG_IDS)[1], "possible_forfeit")

    def test_source_marked_forfeit_skipped_even_with_normal_scores(self):
        m = match(sets=[(25, 20), (25, 18)])
        m["forfeit"] = True
        self.assertEqual(logic.evaluate(m, OG_IDS)[1], "possible_forfeit")

    def test_inconsistent(self):
        m = match(sets=[(20, 25), (18, 25)], winner=OG1)
        self.assertEqual(logic.evaluate(m, OG_IDS)[1], "inconsistent")


class Tweets(unittest.TestCase):
    def setUp(self):
        os.environ.pop("TWEET_SUFFIX", None)

    def test_enough_templates_and_clean(self):
        self.assertGreaterEqual(len(logic.TEMPLATES), 8)
        for bad in ("crush", "destroy", "demolish"):
            self.assertFalse(any(bad in t.lower() for t in logic.TEMPLATES))

    def test_consecutive_indices_differ(self):
        texts = [logic.build_tweet("OG 16 Black", "Rival", ["25-20", "25-18"], i) for i in range(len(logic.TEMPLATES) + 1)]
        for x, y in zip(texts, texts[1:]):
            self.assertNotEqual(x, y)

    def test_length_cap_long_opponent(self):
        opp = "Very Long Club Name " * 30
        for i in range(len(logic.TEMPLATES)):
            text = logic.build_tweet("OG 16 Black", opp, ["25-20", "25-18", "15-12"], i, suffix="#OGVBC")
            self.assertLessEqual(logic.weighted_length(text), 280)
        self.assertIn("…", text)

    def test_suffix_appended_and_dropped(self):
        t = logic.build_tweet("OG 16 Black", "Rival", ["25-20", "25-18"], 0, suffix="Go Gold")
        self.assertTrue(t.endswith("\nGo Gold"))
        long_suffix = "x" * 270
        t = logic.build_tweet("OG 16 Black", "Rival", ["25-20", "25-18"], 0, suffix=long_suffix)
        self.assertNotIn("xxx", t)
        self.assertLessEqual(logic.weighted_length(t), 280)

    def test_weighted_length(self):
        self.assertEqual(logic.weighted_length("abc"), 3)
        self.assertEqual(logic.weighted_length("\U0001F3D0"), 2)


if __name__ == "__main__":
    unittest.main()
