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
# Composio Connect (consumer) keys start with "ck_". They only work against the
# Connect MCP endpoint, sent as x-consumer-api-key, where tools run through the
# COMPOSIO_MULTI_EXECUTE_TOOL meta tool with an explicit account. Project keys
# ("ak_...") use the REST endpoint above.
MCP_URL = "https://connect.composio.dev/mcp"
MCP_PROTOCOL = "2025-06-18"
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


def _is_consumer_key(key):
    return key.startswith("ck_")


def _parse_mcp_body(raw, content_type):
    """MCP streamable HTTP answers with plain JSON or an SSE stream. Return the
    last JSON-RPC message found."""
    text = raw.decode("utf-8", "replace")
    if "text/event-stream" in (content_type or ""):
        msgs = []
        for line in text.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk:
                    try:
                        msgs.append(json.loads(chunk))
                    except ValueError:
                        pass
        if not msgs:
            raise ComposioError("empty event stream from Composio Connect")
        return msgs[-1]
    return json.loads(text) if text.strip() else {}


def _mcp_post(body, key, session_id=None):
    headers = {"Content-Type": "application/json",
               "Accept": "application/json, text/event-stream",
               "x-consumer-api-key": key,
               "MCP-Protocol-Version": MCP_PROTOCOL,
               "User-Agent": "Mozilla/5.0 (compatible; OGVBC-results-bot)"}
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    req = urllib.request.Request(MCP_URL, data=json.dumps(body).encode("utf-8"),
                                 method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return (_parse_mcp_body(resp.read(), resp.headers.get("Content-Type")),
                    resp.headers.get("Mcp-Session-Id"))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")[:1000]
        raise ComposioError("HTTP %s from Composio Connect: %s" % (exc.code, text))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ComposioError("Composio Connect request failed: %s" % exc)


def _execute_via_connect(slug, arguments, key):
    """Run one tool through Composio Connect's MCP endpoint, on the explicit account."""
    init, session_id = _mcp_post({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": MCP_PROTOCOL, "capabilities": {},
                   "clientInfo": {"name": "ogvbc-win-bot", "version": "1"}}}, key)
    if init.get("error"):
        raise ComposioError("Composio Connect initialize failed: %s" % init["error"])
    _mcp_post({"jsonrpc": "2.0", "method": "notifications/initialized"}, key, session_id)
    reply, _ = _mcp_post({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "COMPOSIO_MULTI_EXECUTE_TOOL", "arguments": {
            "tools": [{"tool_slug": slug, "arguments": arguments, "account": _account_id()}],
            "sync_response_to_workbench": False,
            "thought": "OGVBC win bot: %s" % slug,
            "current_step": slug}}}, key, session_id)
    if reply.get("error"):
        raise ComposioError("Composio Connect error: %s" % reply["error"])
    result = reply.get("result") or {}
    texts = [c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text"]
    try:
        outer = json.loads(texts[0]) if texts else {}
    except ValueError:
        raise ComposioError("Composio Connect returned non-JSON: %s" % (texts[0][:500] if texts else ""))
    items = ((outer.get("data") or {}).get("results") or [])
    inner = (items[0].get("response") if items else None) or {}
    if result.get("isError") or not inner.get("successful", False):
        detail = inner.get("error") or (inner.get("data") or {}).get("message") or outer.get("error") or texts[:1]
        raise ComposioError("Composio reported failure: %s" % str(detail)[:1000])
    return inner.get("data") or {}


def _execute(slug, arguments):
    key = _api_key()
    if _is_consumer_key(key):
        return _execute_via_connect(slug, arguments, key)
    payload = {"connected_account_id": _account_id(), "arguments": arguments}
    user_id = os.environ.get("COMPOSIO_USER_ID", "").strip()
    if user_id:
        payload["user_id"] = user_id
    req = urllib.request.Request(
        BASE + slug, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"x-api-key": key, "Content-Type": "application/json",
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
