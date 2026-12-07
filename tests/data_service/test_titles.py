import pytest

from data_service.models import Title


def test_list_titles_empty(client):
    resp = client.get("/titles")
    assert resp.status_code == 200
    assert resp.json() == []


def test_list_titles_returns_seeded_title(client, sample_title):
    resp = client.get("/titles")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["id"] == sample_title.id
    assert body[0]["title"] == "Inception"


def test_list_titles_filters_by_query(client, sample_title):
    assert len(client.get("/titles", params={"q": "incep"}).json()) == 1
    assert len(client.get("/titles", params={"q": "nomatch"}).json()) == 0


@pytest.fixture()
def avengers_titles(db_session) -> None:
    for id_, name, pop in [
        (299534, "Avengers: Endgame", 68.0),
        (299536, "Avengers: Infinity War", 90.0),  # more popular, worse match
        (969681, "Spider-Man: Brand New Day", 50.0),
    ]:
        db_session.add(Title(id=id_, title=name, popularity=pop, adult=False))
    db_session.commit()


@pytest.mark.parametrize(
    ("q", "expected_first_id"),
    [
        ("Avengers Endgame", 299534),  # stored with a colon
        ("spiderman brand new day", 969681),  # no hyphen, no colon
        ("incepshun", 27205),  # typo
    ],
)
def test_list_titles_fuzzy_match_ranks_best_first(
    client, sample_title, avengers_titles, q, expected_first_id
):
    # Regression: these returned [] with the old exact-substring ilike
    # (evals/agent/eval_set.json f1-lookup-* cases).
    body = client.get("/titles", params={"q": q}).json()
    assert body, f"no results for {q!r}"
    assert body[0]["id"] == expected_first_id


def test_list_titles_relevance_beats_popularity(client, avengers_titles):
    # Infinity War is more popular, but Endgame is the exact match.
    body = client.get("/titles", params={"q": "Avengers Endgame"}).json()
    assert [t["id"] for t in body[:2]] == [299534, 299536]


@pytest.fixture()
def filter_titles(db_session) -> None:
    """Five titles that differ on genre, year and runtime, so each filter
    removes a known subset. Runtime None = unknown."""
    from datetime import date

    from data_service.models import Genre

    comedy = Genre(id=35, name="Comedy")
    scifi = Genre(id=878, name="Science Fiction")
    rows = [
        # id, title, release_date, runtime, genres
        (81001, "Short 90s Comedy", date(1995, 6, 1), 85, [comedy]),
        (81002, "Long 90s Comedy", date(1994, 6, 1), 140, [comedy]),
        (81003, "Short 80s SciFi", date(1986, 6, 1), 96, [scifi]),
        (81004, "Long 2010s SciFi", date(2014, 6, 1), 169, [scifi]),
        (81005, "Unknown Runtime Comedy", date(1997, 6, 1), None, [comedy]),
    ]
    for id_, name, released, runtime, genres in rows:
        db_session.add(
            Title(
                id=id_,
                title=name,
                release_date=released,
                runtime=runtime,
                popularity=float(id_ - 81000),
                adult=False,
                genres=genres,
            )
        )
    db_session.commit()


def _ids(resp) -> set[int]:
    assert resp.status_code == 200, resp.text
    return {t["id"] for t in resp.json()}


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"year_from": 1990}, {81001, 81002, 81004, 81005}),
        ({"year_to": 1989}, {81003}),
        ({"year_from": 1990, "year_to": 1999}, {81001, 81002, 81005}),
        # bounds are inclusive
        ({"year_from": 1995, "year_to": 1995}, {81001}),
        ({"min_runtime": 140}, {81002, 81004}),
        ({"max_runtime": 96}, {81001, 81003}),
        ({"min_runtime": 85, "max_runtime": 96}, {81001, 81003}),
    ],
)
def test_list_titles_range_filters(client, filter_titles, params, expected):
    assert _ids(client.get("/titles", params=params)) == expected


def test_list_titles_unknown_runtime_excluded_by_runtime_filter(client, filter_titles):
    # NULL runtime never satisfies a runtime bound, but still shows up
    # when no runtime filter is set.
    assert 81005 not in _ids(client.get("/titles", params={"max_runtime": 500}))
    assert 81005 in _ids(client.get("/titles", params={"genre": "Comedy"}))


def test_list_titles_filters_combine(client, filter_titles):
    params = {"genre": "Comedy", "year_from": 1990, "year_to": 1999, "max_runtime": 100}
    assert _ids(client.get("/titles", params=params)) == {81001}


def test_list_titles_filters_combine_with_query(client, filter_titles):
    params = {"q": "SciFi", "year_from": 2000}
    assert _ids(client.get("/titles", params=params)) == {81004}


def test_list_titles_summary_includes_runtime(client, filter_titles):
    body = client.get("/titles", params={"year_to": 1989}).json()
    assert body == [
        {
            "id": 81003,
            "title": "Short 80s SciFi",
            "release_date": "1986-06-01",
            "runtime": 96,
            "popularity": 3.0,
            "vote_average": None,
        }
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"year_from": 1500},
        {"year_to": 3000},
        {"min_runtime": -1},
        {"max_runtime": -5},
    ],
)
def test_list_titles_rejects_out_of_range_filters(client, params):
    assert client.get("/titles", params=params).status_code == 422


@pytest.mark.parametrize(
    "params",
    [
        {"year_from": 2000, "year_to": 1990},
        {"min_runtime": 120, "max_runtime": 90},
    ],
)
def test_list_titles_rejects_inverted_ranges(client, params):
    # An inverted range would silently return [] and the agent would read
    # that as "no such movies"; fail loudly instead.
    assert client.get("/titles", params=params).status_code == 422


def test_get_title_detail(client, sample_title):
    resp = client.get(f"/titles/{sample_title.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == sample_title.id
    assert body["genres"] == []
    assert body["cast"] == []


def test_get_title_detail_404(client):
    resp = client.get("/titles/999999")
    assert resp.status_code == 404


def test_list_titles_zero_runtime_treated_as_unknown(client, db_session):
    # TMDB stores some unknown runtimes as 0; they must not pass max_runtime.
    db_session.add(Title(id=81099, title="Zero Runtime", runtime=0, adult=False))
    db_session.commit()
    assert 81099 not in _ids(client.get("/titles", params={"max_runtime": 90}))
    assert 81099 not in _ids(client.get("/titles", params={"min_runtime": 0}))
    assert 81099 in _ids(client.get("/titles"))
