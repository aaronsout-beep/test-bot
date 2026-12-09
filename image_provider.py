"""Image provider for API-Football team crests and player portraits."""
from api_football_provider import APIFootball

def get_team_logo(api: APIFootball, team_id, logo_url=None):
    if not team_id:
        return None
    return api.team_logo(team_id, logo_url)

def get_player_photo(api: APIFootball, player_id):
    if not player_id:
        return None
    return api.player_photo(player_id)
