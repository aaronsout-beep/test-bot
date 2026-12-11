"""Provider-neutral image access for the configured football source."""

def get_team_logo(api, team_id, logo_url=None):
    if not team_id:
        return None
    return api.team_logo(team_id, logo_url)

def get_player_photo(api, player_id):
    if not player_id:
        return None
    return api.player_photo(player_id)
