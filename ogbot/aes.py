"""Advanced Event Systems (AES) adapter. NOT IMPLEMENTED YET.

AES results live at https://results.advancedeventsystems.com/api/event/{key}
and use PascalCase fields. When this gets built, it must return the same
normalized match dicts as ogbot.otto:

  {source:"aes", event_key, match_id, team_a_id, team_a_name, team_b_id,
   team_b_name, sets:[(a,b),...], winner_id, finished_ms, division}

so ogbot.logic works on them unchanged.
"""


def get_event(event_key):
    raise NotImplementedError("AES support is not built yet; see module docstring.")


def get_teams(event_key):
    raise NotImplementedError("AES support is not built yet; see module docstring.")


def get_matches(event, teams):
    raise NotImplementedError("AES support is not built yet; see module docstring.")
