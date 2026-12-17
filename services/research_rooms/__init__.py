"""Viral Video Factory v7.0 — 4 Research & Script Rooms + Shared ScriptDraft Vault."""

from services.research_rooms.draft_vault import (
    delete_script_draft,
    delete_series_bible,
    get_script_draft,
    get_series_bible,
    list_script_drafts,
    list_series_bibles,
    mark_draft_sent_to_production,
    record_interactive_votes,
    save_script_draft,
    save_series_bible,
    update_script_draft,
)
from services.research_rooms.room_engine import (
    OTHER_GENRES_CATALOG,
    continue_interactive_branch,
    fetch_genre_fact_sheet,
    generate_interactive_episode,
    generate_other_genre_script,
    generate_series_bible_ai,
    generate_series_episode_script,
    generate_trend_script,
)

__all__ = [
    "OTHER_GENRES_CATALOG",
    "continue_interactive_branch",
    "delete_script_draft",
    "delete_series_bible",
    "fetch_genre_fact_sheet",
    "generate_interactive_episode",
    "generate_other_genre_script",
    "generate_series_bible_ai",
    "generate_series_episode_script",
    "generate_trend_script",
    "get_script_draft",
    "get_series_bible",
    "list_script_drafts",
    "list_series_bibles",
    "mark_draft_sent_to_production",
    "record_interactive_votes",
    "save_script_draft",
    "save_series_bible",
    "update_script_draft",
]
