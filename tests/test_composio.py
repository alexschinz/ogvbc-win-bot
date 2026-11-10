import json
import os
import unittest
from unittest import mock

from ogbot import composio_twitter as ct


def connect_reply(inner):
    """Shape of a real COMPOSIO_MULTI_EXECUTE_TOOL reply through Composio Connect."""
    outer = {"successful": inner.get("successful", False),
             "data": {"results": [{"response": inner, "tool_slug": "X", "index": 0}]}}
    return {"jsonrpc": "2.0", "id": 2,
            "result": {"content": [{"type": "text", "text": json.dumps(outer)}]}}


class ConnectPath(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {
            "COMPOSIO_API_KEY": "ck_test", "COMPOSIO_TWITTER_ACCOUNT_ID": "twitter_iguana-itea",
            "EXPECTED_TWITTER_HANDLE": "ogvbc1989"})
        self.env.start()
        self.calls = []

    def tearDown(self):
        self.env.stop()

    def fake(self, final):
        def _post(body, key, session_id=None):
            self.calls.append((body, key, session_id))
            if body.get("method") == "initialize":
                return {"jsonrpc": "2.0", "id": 1, "result": {}}, "sess-1"
            if body.get("method") == "notifications/initialized":
                return {}, None
            return final, None
        return _post

    def test_whoami_uses_connect_with_explicit_account(self):
        reply = connect_reply({"successful": True, "data": {"data": {
            "id": "1938345932757880832", "username": "ogvbc1989"}}})
        with mock.patch.object(ct, "_mcp_post", self.fake(reply)):
            self.assertEqual(ct.assert_expected_account(), "ogvbc1989")
        body, key, sid = self.calls[-1]
        self.assertEqual(key, "ck_test")
        self.assertEqual(sid, "sess-1")
        tool = body["params"]["arguments"]["tools"][0]
        self.assertEqual(tool["tool_slug"], "TWITTER_USER_LOOKUP_ME")
        self.assertEqual(tool["account"], "twitter_iguana-itea")

    def test_wrong_account_refused(self):
        reply = connect_reply({"successful": True, "data": {"data": {"username": "ADSstrategies"}}})
        with mock.patch.object(ct, "_mcp_post", self.fake(reply)):
            with self.assertRaises(ct.ComposioError):
                ct.assert_expected_account()

    def test_post_returns_tweet_id(self):
        reply = connect_reply({"successful": True, "data": {"data": {
            "id": "2120009124821737924", "text": "hi"}}})
        with mock.patch.object(ct, "_mcp_post", self.fake(reply)):
            self.assertEqual(ct.post("hi"), "2120009124821737924")

    def test_failure_surfaces_error_text(self):
        reply = connect_reply({"successful": False, "error": "credits depleted (402)"})
        with mock.patch.object(ct, "_mcp_post", self.fake(reply)):
            with self.assertRaises(ct.ComposioError) as cm:
                ct.post("hi")
        self.assertIn("credits depleted", str(cm.exception))

    def test_project_key_still_uses_rest(self):
        with mock.patch.dict(os.environ, {"COMPOSIO_API_KEY": "ak_test"}), \
                mock.patch.object(ct, "_mcp_post", side_effect=AssertionError("must not use Connect")), \
                mock.patch.object(ct.urllib.request, "urlopen", side_effect=ct.urllib.error.URLError("offline")):
            with self.assertRaises(ct.ComposioError):
                ct.whoami()


class SseParsing(unittest.TestCase):
    def test_event_stream_takes_last_message(self):
        raw = b'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"ok":1}}\n\n'
        self.assertEqual(ct._parse_mcp_body(raw, "text/event-stream")["result"], {"ok": 1})

    def test_plain_json(self):
        self.assertEqual(ct._parse_mcp_body(b'{"a": 1}', "application/json"), {"a": 1})


if __name__ == "__main__":
    unittest.main()
