# OGVBC win tweeter

Checks OTTO Event or Advanced Event Systems (AES) results every 15 minutes during a tournament. When an Orlando Gold team wins, it tweets the result from @ogvbc1989 through Composio. Example: "OG 18 Black takes down Ocean Bay 18 Quiksilver 26-24, 26-24!"

The script uses only the Python standard library, so there's nothing to install.

## How it works (OTTO; AES is covered further down)

1. `dashboard-api.use1.ottoevent.ai/public/events/{ottoId}` turns the OTTO event number (the one in the ottoevent.ai URL) into the internal results key, the event days and the timezone.
2. The public GraphQL API at `events.ottoevent.ai/api/esw/graphql` lists the teams. OG teams are the ones in the "Orlando Gold..." club or with "OGOLD" in their team code. That rule also catches teams like OG JAX 18 Black, but not Golden Bulls or Orlando Zone.
3. Matches are pulled with one call per event day. A match only counts as a win if all of these are true:
   - It's finished.
   - The OG team is the listed winner.
   - The set scores agree with that.
   - It isn't OG vs OG.
   - It doesn't look like a forfeit (the loser scored 0 in every set).
4. Scores are flipped so OG's come first. The wording rotates through 8 classy templates and is checked against Twitter's 280 limit.
5. `state/posted.json` records every match it handles, so nothing posts twice. GitHub Actions commits that file back to the repo after each run.

## Safety rails

- Dry run is the default. Posting only happens when both of these are true: `--live` is passed, and `DRY_RUN` is set to `0` or `false`. In GitHub that also needs the repo variable `LIVE_ENABLED=true`.
- The Twitter account comes only from `COMPOSIO_TWITTER_ACCOUNT_ID`. The script never falls back to Composio's default Twitter account, whichever account that happens to be.
- Before the first post of every run, it asks Composio who the connected account is. If the answer isn't @ogvbc1989 it stops, and it always refuses @ADSstrategies.
- A run posts at most 4 tweets. Wins more than 3 hours old are recorded and skipped rather than posted, so restarting after downtime or pointing the bot at an old event never floods the feed.
- Every tweet is written to state before it's sent. If a post fails partway, the next run retries with the exact same text, so Twitter rejects it as a duplicate instead of posting it twice.
- Tournament-hours gate: it only posts on event days, 7:00 to 10:59 PM in the event's timezone. Use `--ignore-schedule` to override.

## Commands

```bash
python3 run.py --otto-event 26470 --ignore-schedule --verbose   # dry run, prints tweets
python3 run.py --aes-event PTAwMDAwNDUwMzI90 --ignore-schedule --verbose   # same, for an AES event
COMPOSIO_API_KEY=... COMPOSIO_TWITTER_ACCOUNT_ID=... python3 run.py --whoami   # confirm the account
python3 -m unittest discover -s tests -v
```

## GitHub Actions setup (one time)

1. Create a **private** GitHub repo and push this folder to it.
2. Under Settings, Secrets and variables, Actions, add these **secrets**:
   - `COMPOSIO_API_KEY`: from dashboard.composio.dev, Settings, API Keys.
   - `COMPOSIO_TWITTER_ACCOUNT_ID`: the connected account id for @ogvbc1989. In the Composio dashboard, open Connected Accounts, then Twitter, and copy the id on the ogvbc1989 row. As of 2026-11-09 the working connection is `twitter_iguana-itea` (through the OG X app in the Tournament Updates pay-per-use project; the old `twitter_shop-streng` connection is dead); the REST id may look like `ca_...`. Run `--whoami` locally to confirm it prints `@ogvbc1989`.
   - `COMPOSIO_USER_ID`: only needed if Composio asks for it. It's the user id that owns the connection.
3. Add these **variables**:
   - `OTTO_EVENT_ID` = `270189` (2026 Fall Classic). Or `AES_EVENT_ID` for an AES tournament (see below). Set only one of the two.
   - `LIVE_ENABLED` = `false` for now.
4. Under Actions, Tweet OGVBC wins, choose Run workflow with dry_run = true and check the log.
5. When you're ready, set `LIVE_ENABLED` to `true`. From then on the scheduled runs post.

GitHub's own schedule is unreliable on small repos (during The Reckoning it fired only a few times a day), so it is just a starter. Once any run starts inside the tournament window, from 6 PM the evening before day 1 through 11 PM on the last day, that run checks results every 15 minutes by itself and hands off to a fresh run before GitHub's 6-hour job limit. Outside the window a run checks once and exits. This only costs nothing because the repo is public (public repos get unlimited Actions minutes). Secrets stay private either way.

## Advanced Event Systems (AES) tournaments

The bot also reads AES results. To point it at one, open the event on results.advancedeventsystems.com and paste the whole address (or just the key at the end of it, like `PTAwMDAwNDUwMzI90`) into the `AES_EVENT_ID` repo variable. Then clear `OTTO_EVENT_ID`. The bot stops with an error if both are set, so it can never mix the two up. For a one-off, use Run workflow and fill in `aes_event_id`, still with `OTTO_EVENT_ID` empty. Locally, it's `--aes-event` or the `AES_EVENT_ID` env var.

How AES data differs:

- No timezone. AES doesn't say where the event is, so the bot looks up the venue's state and picks that state's timezone. If it can't, it uses Eastern. Times at the venue are plain wall-clock times, and the bot converts them properly.
- No finish time. AES only has the scheduled slot for each match. The bot treats the end of that slot as the finish time, which is usually close. The 3-hour "too old to tweet" rule uses it.
- Teams. One call lists every team at the event, and the same OG rule picks out ours. Opponent names come from the match data.
- Scores. The bot uses AES's team-ordered set scores. The "ScoreText" field puts the winner's score first, so it's ignored.
- Calls per run. About 3 plus 2 per OG team, so roughly 15 for a typical weekend.
- Forfeits and unfinished matches are skipped, same as OTTO. AES marks forfeits outright, and the bot honors that flag.
- Not published yet. If an event has no results or schedule yet (OTTO with no results id, or AES with no days scheduled), the run prints one line and exits cleanly, so the scheduled runs before a tournament stay green.

## Pointing it at a new tournament

For OTTO, open the event on ottoevent.ai and take the number from the URL, e.g. `ottoevent.ai/event/270189`. Then set the repo variable `OTTO_EVENT_ID` to that number. That's it: dates, timezone and teams all come from the event. For an AES tournament, set `AES_EVENT_ID` to the results address or key instead, and clear `OTTO_EVENT_ID`. For a one-off, use Run workflow and fill in `otto_event_id` or `aes_event_id`. Set `LIVE_ENABLED` back to `false` between tournaments if you want to be extra careful. Outside event days it does nothing anyway.
