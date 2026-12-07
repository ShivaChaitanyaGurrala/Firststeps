from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from data_service.db import get_db
from data_service.schemas.catalog import TitleDetail, TitleSummary
from data_service.services import titles_service

router = APIRouter(prefix="/titles", tags=["titles"])


@router.get("", response_model=list[TitleSummary])
def list_titles(
    genre: str | None = None,
    q: str | None = None,
    year_from: int | None = Query(default=None, ge=1870, le=2100),
    year_to: int | None = Query(default=None, ge=1870, le=2100),
    min_runtime: int | None = Query(default=None, ge=0),
    max_runtime: int | None = Query(default=None, ge=0),
    sort: str = Query(
        default="popularity", pattern="^(popularity|vote_average|release_date|title)$"
    ),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    # An inverted range would match nothing and read as "no such movies";
    # reject it so the caller (usually the agent) sees its own mistake.
    if year_from is not None and year_to is not None and year_from > year_to:
        raise HTTPException(422, "year_from must be <= year_to")
    if min_runtime is not None and max_runtime is not None and min_runtime > max_runtime:
        raise HTTPException(422, "min_runtime must be <= max_runtime")
    return titles_service.list_titles(
        db,
        genre=genre,
        q=q,
        year_from=year_from,
        year_to=year_to,
        min_runtime=min_runtime,
        max_runtime=max_runtime,
        sort=sort,
        limit=limit,
        offset=offset,
    )


@router.get("/{title_id}", response_model=TitleDetail)
def get_title(title_id: int, db: Session = Depends(get_db)) -> TitleDetail:
    title = titles_service.get_title(db, title_id)
    return titles_service.to_title_detail(title)
