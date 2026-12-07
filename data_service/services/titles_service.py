from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from data_service.models.catalog import Genre, Title

# Title search uses Postgres pg_trgm (CREATE EXTENSION pg_trgm; see init_db).
# word_similarity(q, title) scores how well q matches the best-matching run
# of words in the title, ignoring punctuation and case: "Avengers Endgame"
# -> "Avengers: Endgame" = 1.0, "spiderman brand new day" -> "Spider-Man:
# Brand New Day" = 0.81, typo "incepshun" -> "Inception" = 0.50.
# 0.5 keeps one-typo matches; below it, noise grows fast (measured on the
# seeded catalog 2026-12-04). Short single words are the weak spot ("nolan"
# also scores 0.5 against "No Way Home"); ranking by score keeps real
# matches first. 1,500 titles: no trigram index needed yet; add a GIN
# gin_trgm_ops index on titles.title (and switch to the `<%` operator,
# which uses it) if the catalog grows large.
TITLE_MATCH_THRESHOLD = 0.5
from data_service.schemas.catalog import CastMemberOut, CrewMemberOut, GenreOut, TitleDetail
from data_service.services.exceptions import TitleNotFoundError


def list_titles(
    db: Session,
    *,
    genre: str | None = None,
    q: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    min_runtime: int | None = None,
    max_runtime: int | None = None,
    sort: str = "popularity",
    limit: int = 20,
    offset: int = 0,
) -> list[Title]:
    query = db.query(Title)
    if genre:
        query = query.join(Title.genres).filter(Genre.name.ilike(genre))
    # Range filters are inclusive. Titles with a NULL release_date/runtime
    # drop out whenever that filter is set (SQL NULL comparisons are never
    # true), which is what a caller asking "under 100 minutes" wants. TMDB
    # also stores unknown runtimes as 0, so any runtime filter treats 0 as
    # unknown too, otherwise those titles would pass every max_runtime.
    if year_from is not None:
        query = query.filter(func.extract("year", Title.release_date) >= year_from)
    if year_to is not None:
        query = query.filter(func.extract("year", Title.release_date) <= year_to)
    if min_runtime is not None or max_runtime is not None:
        query = query.filter(Title.runtime > 0)
    if min_runtime is not None:
        query = query.filter(Title.runtime >= min_runtime)
    if max_runtime is not None:
        query = query.filter(Title.runtime <= max_runtime)
    sort_column = getattr(Title, sort)
    sort_order = sort_column.desc() if sort != "title" else sort_column.asc()

    if q:
        score = func.word_similarity(q, Title.title)
        # Substring match kept as well, so a short fragment ("incep") still
        # matches even when its trigram score is under the threshold.
        query = query.filter(
            or_(Title.title.ilike(f"%{q}%"), score >= TITLE_MATCH_THRESHOLD)
        )
        # With a search term, relevance comes first; `sort` breaks ties
        # (e.g. the several "Avengers: ..." titles that all score 0.53).
        query = query.order_by(score.desc(), sort_order)
    else:
        query = query.order_by(sort_order)

    return query.offset(offset).limit(limit).all()


def get_title(db: Session, title_id: int) -> Title:
    title = db.get(Title, title_id)
    if title is None:
        raise TitleNotFoundError(f"Title {title_id} not found")
    return title


def to_title_detail(title: Title) -> TitleDetail:
    cast = sorted(
        (c for c in title.credits if c.role == "cast"),
        key=lambda c: c.order if c.order is not None else 999,
    )
    crew = [c for c in title.credits if c.role == "crew"]
    return TitleDetail(
        id=title.id,
        title=title.title,
        overview=title.overview,
        release_date=title.release_date,
        runtime=title.runtime,
        status=title.status,
        vote_average=title.vote_average,
        vote_count=title.vote_count,
        adult=title.adult,
        softcore=title.softcore,
        collection_id=title.collection_id,
        collection_name=title.collection_name,
        genres=[GenreOut(id=g.id, name=g.name) for g in title.genres],
        cast=[
            CastMemberOut(
                person_id=c.person_id, name=c.person.name, character=c.character, order=c.order
            )
            for c in cast[:10]
        ],
        crew=[CrewMemberOut(person_id=c.person_id, name=c.person.name, job=c.job) for c in crew],
    )
