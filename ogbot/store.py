"""JSON state file. Keys are '{event_key}:{match_id}'."""
import datetime as dt
import json
import os

DEFAULT_PATH = os.path.join("state", "posted.json")


def make_key(event_key, match_id):
    return "%s:%s" % (event_key, match_id)


def load(path=DEFAULT_PATH):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("template_counter", 0)
    data.setdefault("matches", {})
    return data


def save(data, path=DEFAULT_PATH):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def record(data, key, status, tweet_id=None, text=None):
    data["matches"][key] = {
        "status": status,
        "tweet_id": tweet_id,
        "text": text,
        "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
