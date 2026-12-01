"""Watchlist CRUD tools — thin 1:1 wrappers around the watchlist endpoints.

Third in the M1 build order, alongside rating_tools.py and list_tools.py —
the write tools, built after the read tools are validated.

M3 TODO(you): add_to_watchlist is one of the two writes http_client.py's
docstring calls out as safe to retry (upsert-by-id at the service layer).
Once that retry lands there, catch errors.DataServiceError here and
re-raise as mcp.server.mcpserver.exceptions.ToolError(str(exc)) — see
errors.py for the full pattern.
"""

from typing import Annotated, cast
from pydantic import Field
from typing_extensions import TypedDict

from mcp_instance import mcp
from mcp.types import ToolAnnotations
from http_client import DataServiceClient
from mcp.server.mcpserver.exceptions import ToolError
from errors import DataServiceError

_client = DataServiceClient()


class AddToWatchlistResult(TypedDict):
    id: int
    title_id: int
    title: str
    added_at: str
    notes: str | None


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
def add_to_watchlist(
    title_id: Annotated[int, Field(description="The TMDB id of the movie to add")],
    notes: Annotated[
        str | None, Field(default=None, description="Optional free-text note")
    ] = None,
) -> AddToWatchlistResult:
    """Given a title id Add a title to the watchlist."""
    try:
        response = _client.add_to_watchlist(title_id, notes)
    except DataServiceError as exc:
        raise ToolError(str(exc)) from exc
    return cast(AddToWatchlistResult, response)


class RemoveFromWatchlistResult(TypedDict):
    success: bool


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
def remove_from_watchlist(
    watchlist_id: Annotated[
        int, Field(description="The watchlist entry's own id (not the title id)")
    ],
) -> RemoveFromWatchlistResult:
    """Given a watchlist entry id, remove it from the watchlist."""
    try:
        _client.remove_from_watchlist(watchlist_id)
    except DataServiceError as exc:
        raise ToolError(str(exc)) from exc
    return {"success": True}


class WatchlistHit(TypedDict):
    id: int
    title_id: int
    title: str
    added_at: str
    notes: str | None


class ListWatchlistResult(TypedDict):
    items: list[WatchlistHit]


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def list_watchlist() -> ListWatchlistResult:
    """Lists everything currently on the watchlist."""
    try:
        response = _client.list_watchlist()
    except DataServiceError as exc:
        raise ToolError(str(exc)) from exc
    return cast(ListWatchlistResult, {"items": response})
