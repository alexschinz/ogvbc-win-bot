#!/usr/bin/env python3
"""Tweet OGVBC match wins from OTTO Event or Advanced Event Systems (AES) results.

Dry run is the default. Live posting needs BOTH the --live flag and the env
var DRY_RUN set to exactly "0" or "false". Zoneinfo needs tz data; GitHub
Actions ubuntu runners ship with tzdata.
"""
import argparse
import datetime as dt
import os
import sys
from zoneinfo import ZoneInfo

from ogbot import aes, composio_twitter, logic, otto, store


def env_truthy(val):
    return val is not None and val.strip().lower() in ("1", "true", "yes", "on")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--otto-event", default=os.environ.get("OTTO_EVENT_ID") or None)
    p.add_argument("--aes-event", default=os.environ.get("AES_EVENT_ID") or None,
                   help="AES event key or results URL")
    p.add_argument("--dry-run", action="store_true", help="force dry run")
    p.add_argument("--live", action="store_true", help="allow posting (also needs DRY_RUN=0 or false)")
    p.add_argument("--whoami", action="store_true", help="check the connected Twitter account is the expected one, then exit (never posts)")
    p.add_argument("--chain-status", action="store_true",
                   help="exit 0 if the tournament window is open (6 PM the night before day 1 through 11 PM on the last day), else 1")
    p.add_argument("--ignore-schedule", action="store_true")
    p.add_argument("--max-posts", type=int, default=4)
    p.add_argument("--max-age-hours", type=float, default=3.0)
    p.add_argument("--state", default=store.DEFAULT_PATH)
    p.add_argument("--verbose", action="store_true")
    return p.parse_args(argv)


def is_live(args):
    if args.dry_run or not args.live:
        return False
    return (os.environ.get("DRY_RUN") or "").strip().lower() in ("0", "false")


def in_tournament_hours(event, now_utc):
    local = now_utc.astimezone(ZoneInfo(event["timezone"]))
    return local.date().isoformat() in event["days"] and 7 <= local.hour <= 22, local


def chain_window(event, now_utc):
    """Is the bot's keep-running window open? From 6 PM local the evening before
    the first event day until 11 PM local on the last event day."""
    tz = ZoneInfo(event["timezone"])
    local = now_utc.astimezone(tz)
    days = sorted(event.get("days") or [])
    if not days:
        return False, local
    first = dt.date.fromisoformat(days[0])
    last = dt.date.fromisoformat(days[-1])
    start = dt.datetime.combine(first - dt.timedelta(days=1), dt.time(18, 0), tzinfo=tz)
    end = dt.datetime.combine(last, dt.time(23, 0), tzinfo=tz)
    return start <= local <= end, local


def main(argv=None):
    args = parse_args(argv)

    if args.whoami:
        # Read-only account check: asks Composio who the account is and fails
        # unless it is the expected handle. Never posts.
        try:
            handle = composio_twitter.assert_expected_account()
            print("Account check passed: connected as @%s" % handle)
            return 0
        except composio_twitter.ComposioError as exc:
            print("Account check FAILED: %s" % exc)
            return 1

    if args.otto_event and args.aes_event:
        print("Both an OTTO event and an AES event are set. Give exactly one "
              "(--otto-event / OTTO_EVENT_ID or --aes-event / AES_EVENT_ID); clear the other.")
        return 2
    if not (args.otto_event or args.aes_event):
        print("No event given. Use --otto-event or --aes-event, or set OTTO_EVENT_ID or AES_EVENT_ID.")
        return 2

    live = is_live(args)
    if args.aes_event:
        adapter, event_arg = aes, args.aes_event
    else:
        adapter, event_arg = otto, args.otto_event
    try:
        event = adapter.get_event(event_arg)
    except logic.NotPublished as exc:
        print("%s: results not published on %s yet; nothing to do." % (
            exc, "AES" if args.aes_event else "OTTO"))
        return 1 if args.chain_status else 0
    tz = ZoneInfo(event["timezone"])
    now = dt.datetime.now(dt.timezone.utc)

    print("Event: %s (%s) days=%s tz=%s" % (
        event["name"], event["label"], ",".join(event["days"]), event["timezone"]))
    if args.chain_status:
        active, local = chain_window(event, now)
        print("Tournament window %s (%s local)" % (
            "open" if active else "closed", local.strftime("%Y-%m-%d %H:%M %Z")))
        return 0 if active else 1
    print("Mode: %s" % ("LIVE" if live else "DRY RUN"))

    if not args.ignore_schedule:
        ok, local = in_tournament_hours(event, now)
        if not ok:
            print("Outside tournament hours (%s local); nothing to do." % local.strftime("%Y-%m-%d %H:%M %Z"))
            return 0

    teams = adapter.get_teams(event)
    og_ids = {tid for tid, t in teams.items()
              if logic.is_og_team(t["club_name"], t["team_name"], t["team_code"])}
    print("OG teams (%d):" % len(og_ids))
    for tid in sorted(og_ids, key=lambda i: teams[i]["team_name"]):
        print("  %s  %s  [%s]" % (tid, teams[tid]["team_name"], teams[tid]["division_name"]))

    matches = adapter.get_matches(event, teams)
    print("Matches fetched: %d" % len(matches))

    skips = {}
    wins = []
    for m in matches:
        decision, reason, details = logic.evaluate(m, og_ids)
        if decision == "win":
            wins.append((m, details))
        else:
            skips[reason] = skips.get(reason, 0) + 1
            if args.verbose and reason != "not_og":
                print("  skip [%s] %s: %s vs %s %s" % (
                    reason, m["match_name"], m["team_a_name"], m["team_b_name"], details.get("why", "")))
    wins.sort(key=lambda w: w[0]["finished_ms"])

    state = store.load(args.state)
    counter = int(state.get("template_counter", 0))
    done = {k for k, v in state["matches"].items() if v.get("status") in ("posted", "skipped_stale")}
    new_wins = [w for w in wins if store.make_key(w[0]["event_key"], w[0]["match_id"]) not in done]
    suffix = os.environ.get("TWEET_SUFFIX", "")

    if not live:
        print("\nWould tweet %d win(s) (%d already in state):" % (len(new_wins), len(wins) - len(new_wins)))
        for i, (m, d) in enumerate(new_wins, 1):
            text = logic.build_tweet(d["og_name"], d["opp_name"], d["scores"], counter, suffix)
            counter += 1
            when = dt.datetime.fromtimestamp(m["finished_ms"] / 1000, tz).strftime("%a %b %d %I:%M %p %Z")
            print("\n%d. %s | %s | %s (weighted %d)\n   %s" % (
                i, when, m["division"], m["match_name"], logic.weighted_length(text), text.replace("\n", "\n   ")))
        print("\nSummary: wins=%d skipped=%s" % (len(wins), dict(sorted(skips.items()))))
        return 0

    # Live
    errors = 0
    posted = 0
    stale_cutoff_ms = (now.timestamp() - args.max_age_hours * 3600) * 1000
    verified = False
    for m, d in new_wins:
        key = store.make_key(m["event_key"], m["match_id"])
        if m["finished_ms"] < stale_cutoff_ms:
            store.record(state, key, "skipped_stale")
            store.save(state, args.state)
            print("stale, not posting: %s" % key)
            continue
        if posted >= args.max_posts:
            print("max posts reached (%d); remaining wins wait for the next run" % args.max_posts)
            break
        if not verified:
            try:
                handle = composio_twitter.assert_expected_account()
            except composio_twitter.ComposioError as exc:
                print("SAFETY CHECK FAILED, no posts made: %s" % exc)
                return 1
            print("Verified Twitter account: @%s" % handle)
            verified = True
        prior = state["matches"].get(key) or {}
        if prior.get("status") == "pending" and prior.get("text"):
            # A previous attempt may have reached Twitter before failing. Reuse
            # the exact same text so Twitter rejects it as a duplicate instead
            # of us posting the same win twice with different wording.
            text = prior["text"]
        else:
            text = logic.build_tweet(d["og_name"], d["opp_name"], d["scores"], counter, suffix)
            counter += 1
            state["template_counter"] = counter
            store.record(state, key, "pending", None, text)
            store.save(state, args.state)
        try:
            tweet_id = composio_twitter.post(text)
        except composio_twitter.ComposioError as exc:
            if "duplicate" in str(exc).lower():
                store.record(state, key, "posted", None, text)
                store.save(state, args.state)
                print("duplicate content, marked posted: %s" % key)
                continue
            errors += 1
            print("post failed for %s (will retry with same text next run): %s" % (key, exc))
            continue
        posted += 1
        store.record(state, key, "posted", tweet_id, text)
        store.save(state, args.state)
        print("posted %s: %s" % (tweet_id, text))
    print("Summary: posted=%d errors=%d skipped=%s" % (posted, errors, dict(sorted(skips.items()))))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
