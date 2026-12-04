from fastapi import FastAPI, Request, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import sqlite3
from watch_party import party_router

app = FastAPI()

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

with sqlite3.connect("database.db") as conn:
    conn.row_factory = sqlite3.Row

    db_cache = conn.execute("""
        SELECT * FROM movies
        ORDER BY
            CASE WHEN phase LIKE 'Phase %' THEN 0 ELSE 1 END,
            phase,
            timeline_order
    """).fetchall()

    db_cache = [dict(movie) for movie in db_cache]

catalogs = {}

for movie in db_cache:
    catalogs.setdefault(movie["phase"], []).append(movie)

app.include_router(party_router(templates, db_cache))


@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "catalogs": catalogs
        }
    )


@app.get("/watch/{imdb_id}")
def watch(request: Request, imdb_id: str, season: int | None = Query(None, ge=1), episode: int | None = Query(None, ge=1)):
    movies = [movie for movie in db_cache if movie["imdb_id"] == imdb_id]

    if not movies:
        raise HTTPException(status_code=404, detail="Title not found")

    movie = movies[0]
    seasons = []

    if movie["media_type"] == "series":
        seasons = sorted(movie["season"] for movie in movies)

        if season is None:
            season = seasons[0]

        if episode is None:
            episode = 1

        movie = next(
            (movie for movie in movies if movie["season"] == season),
            None
        )

        if movie is None:
            raise HTTPException(status_code=404, detail="Season not found")

    elif season is not None or episode is not None:
        raise HTTPException(status_code=400, detail="Movies do not have seasons or episodes")

    return templates.TemplateResponse(
        request=request,
        name="watch.html",
        context={
            "id": imdb_id,
            "title": movie["title"],
            "movie": movie,
            "season": season,
            "episode": episode,
            "seasons": seasons
        }
    )
