"""search_titles filters (M5 F1: genre, year range, runtime range).

Written against the planned tool contract, before the tool layer exists:
`query` becomes optional, five optional filter args are added, results carry
`release_date` and `runtime`, and a call with nothing set is rejected. These
fail until mcp_server/http_client.py and tools/catalog_tools.py are updated.
Same pattern as test_m3.py: each test opens `mcp_client` itself.
"""

from datetime import date

import pytest

from data_service.models import Genre, Title


@pytest.fixture()
def filter_titles(db_session) -> None:
    comedy = Genre(id=35, name="Comedy")
    scifi = Genre(id=878, name="Science Fiction")
    for id_, name, released, runtime, genres in [
        (82001, "Short 90s Comedy", date(1995, 6, 1), 85, [comedy]),
        (82002, "Long 90s Comedy", date(1994, 6, 1), 140, [comedy]),
        (82003, "Short 80s SciFi", date(1986, 6, 1), 96, [scifi]),
        (82004, "Long 2010s SciFi", date(2014, 6, 1), 169, [scifi]),
    ]:
        db_session.add(
            Title(
                id=id_,
                title=name,
                release_date=released,
                runtime=runtime,
                popularity=float(id_ - 82000),
                adult=False,
                genres=genres,
            )
        )
    db_session.commit()


def _ids(result) -> set[int]:
    assert not result.is_error, result.content
    return {hit["id"] for hit in result.structured_content["results"]}


async def test_filters_only_no_query(mcp_client, filter_titles):
    async with mcp_client as connected:
        result = await connected.call_tool(
            "search_titles",
            {"genre": "Comedy", "year_from": 1990, "year_to": 1999, "max_runtime": 100},
        )
    assert _ids(result) == {82001}


async def test_runtime_range(mcp_client, filter_titles):
    async with mcp_client as connected:
        result = await connected.call_tool(
            "search_titles", {"min_runtime": 90, "max_runtime": 100}
        )
    assert _ids(result) == {82003}


async def test_filters_with_query(mcp_client, filter_titles):
    async with mcp_client as connected:
        result = await connected.call_tool(
            "search_titles", {"query": "SciFi", "year_from": 2000}
        )
    assert _ids(result) == {82004}


async def test_title_only_search_still_works(mcp_client, sample_title):
    # Regression: the existing title lookup must be unchanged.
    async with mcp_client as connected:
        result = await connected.call_tool("search_titles", {"query": "Inception"})
    assert _ids(result) == {sample_title.id}


async def test_hits_include_release_date_and_runtime(mcp_client, filter_titles):
    # The agent needs these in the results so it doesn't call
    # get_title_details per hit to check year/runtime.
    async with mcp_client as connected:
        result = await connected.call_tool("search_titles", {"year_to": 1989})
    hit = result.structured_content["results"][0]
    assert hit["id"] == 82003
    assert hit["runtime"] == 96
    assert hit["release_date"] == "1986-06-01"


async def test_empty_call_is_rejected(mcp_client, filter_titles):
    # No query and no filters would dump the catalog by popularity, which
    # is never what the agent meant.
    async with mcp_client as connected:
        result = await connected.call_tool("search_titles", {})
    assert result.is_error


async def test_inverted_range_is_a_clean_error(mcp_client, filter_titles):
    async with mcp_client as connected:
        result = await connected.call_tool(
            "search_titles", {"year_from": 2000, "year_to": 1990}
        )
    assert result.is_error
    text = " ".join(getattr(block, "text", "") for block in result.content)
    assert "Traceback" not in text
