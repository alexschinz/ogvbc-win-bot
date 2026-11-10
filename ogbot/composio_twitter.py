"""Post to Twitter/X through Composio's REST API (stdlib only).

Safety rules:
- The connected account id comes ONLY from env COMPOSIO_TWITTER_ACCOUNT_ID.
  Missing or empty raises. There is no default account.
- Callers must run assert_expected_account() before the first post.
  It aborts unless the connected handle equals EXPECTED_TWITTER_HANDLE
  (default "ogvbc1989") and always refuses "adsstrategies".
"""
import json
import os
import urllib.error
import urllib.request

BASE = "https://backend.composio.dev/api/v3/tools/execute/"
FORBIDDEN_HANDLES = {"adsstrategies"}


class ComposioError(Exception):
    pass


def _account_id():
    val = os.environ.get("COMPOSIO_TWITTER_ACCOUNT_ID", "").strip()
    if not val:
        raise ComposioError("COMPOSIO_TWITTER_ACCOUNT_ID is required and not set")
    return val


def _api_key():
    val = os.environ.get("COMPOSIO_API_KEY", "").strip()
    if not val:
        raise ComposioError("COMPOSIO_API_KEY is required and not set")
    return val


def _execute(slug, arguments):
    payload = {"connected_account_id": _account_id(), "arguments": arguments}
    user_id = os.environ.get("COMPOSIO_USER_ID", "").strip()
    if user_id:
        payload["user_id"] = user_id
    req = urllib.request.Request(
        BASE + slug, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"x-api-key": _api_key(), "Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0 (compatible; OGVBC-results-bot)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")[:1000]
        raise ComposioError("HTTP %s from Composio: %s" % (exc.code, text))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ComposioError("Composio request failed: %s" % exc)
    if not body.get("successful", False):
        raise ComposioError("Composio reported failure: %s" % (body.get("error") or json.dumps(body)[:1000]))
    return body.get("data") or {}


def _dig(data, key):
    """Look for key in data, data['data'], data['data']['data']."""
    cur = data
    for _ in range(3):
        if isinstance(cur, dict):
            if cur.get(key) is not None:
                return cur[key]
            cur = cur.get("data")
        else:
            break
    return None


def whoami():
    username = _dig(_execute("TWITTER_USER_LOOKUP_ME", {}), "username")
    if not username:
        raise ComposioError("Could not read username from TWITTER_USER_LOOKUP_ME")
    return str(username)


def assert_expected_account():
    """Return the verified handle or raise. Call once before the first post."""
    handle = whoami().lower().lstrip("@")
    expected = (os.environ.get("EXPECTED_TWITTER_HANDLE") or "ogvbc1989").lower().lstrip("@")
    if handle in FORBIDDEN_HANDLES:
        raise ComposioError("Connected account is @%s, which is never allowed" % handle)
    if handle != expected:
        raise ComposioError("Connected account is @%s but expected @%s; aborting" % (handle, expected))
    return handle


def post(text):
    data = _execute("TWITTER_CREATION_OF_A_POST", {"text": text})
    tweet_id = _dig(data, "id")
    # Composio said it succeeded. Even if the id is missing, treat it as posted
    # so the match is never retried (a retry would double-post).
    return str(tweet_id) if tweet_id else None
