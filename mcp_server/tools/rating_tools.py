"""Rating tool — thin 1:1 wrapper around the ratings endpoint.

M3 TODO(you): rate_title is the other write http_client.py's docstring
calls out as safe to retry (upsert-by-title_id at the service layer). Once
that retry lands there, catch errors.DataServiceError here and re-raise as
mcp.server.mcpserver.exceptions.ToolError(str(exc)) — see errors.py.
"""

from typing import Annotated, TypedDict, cast
from pydantic import Field
from mcp_instance import mcp
from mcp.types import ToolAnnotations
from http_client import DataServiceClient
from mcp.server.mcpserver.exceptions import ToolError
from errors import DataServiceError

_client = DataServiceClient()


class RateTitleResult(TypedDict):
    id: int
    title_id: int
    score: int
    rated_at: str
    review: str | None
    title: str


@mcp.tool(
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True),
)
def rate_title(
    title_id: Annotated[int, Field(description="The TMDB id of the movie being rated")],
    score: Annotated[int, Field(ge=1, le=10, description="The rating score from 1-10")],
    review: Annotated[
        str | None, Field(default=None, description="Optional free-text review")
    ] = None,
) -> RateTitleResult:
    """Rate a title from 1-10, optionally with a written review.

    Calling this again for the same title_id updates the existing rating
    rather than creating a duplicate (the backend enforces one rating per title).

    """
    try:
        response = _client.rate_title(title_id, score, review)
    except DataServiceError as exc:
        raise ToolError(str(exc)) from exc
    return cast(RateTitleResult, response)
