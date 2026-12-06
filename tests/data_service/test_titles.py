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
