from fastapi import FastAPI, Request, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import sqlite3
from pydantic import BaseModel, Field
from secrets import token_urlsafe
import asyncio
import math
import time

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

class PartySelection(BaseModel):
    movie_id: int
    episode: int = Field(default=1, ge=1, le=10000)

rooms = {}
catalog = {movie["id"]: movie for movie in db_cache}
PARTY_PAUSE_TIMEOUT = 600

def selection(movie_id, episode=1):
    movie = catalog.get(movie_id)

    if movie is None:
        return None

    return {
        "id": movie["id"],
        "imdb_id": movie["imdb_id"],
        "title": movie["title"],
        "media_type": movie["media_type"],
        "season": movie["season"],
        "episode": episode if movie["media_type"] == "series" else None
    }

def playback(room):
    state = dict(room["playback"])

    if state["playing"]:
        state["position"] += time.monotonic() - room["updated"]

    return state

async def broadcast(room, message):
    for socket in list(room["members"]):
        try:
            await socket.send_json(message)
        except (RuntimeError, WebSocketDisconnect, OSError):
            room["members"].pop(socket, None)

async def send_members(room):
    await broadcast(room, {
        "type": "members",
        "members": list(room["members"].values())
    })


async def expire_paused_room(room_id, room):
    await asyncio.sleep(PARTY_PAUSE_TIMEOUT)

    if rooms.get(room_id) is not room or room["playback"]["playing"]:
        return

    del rooms[room_id]
    await broadcast(room, {"type": "closed", "reason": "Watch party closed after 10 minutes of paused playback."})

    for socket in list(room["members"]):
        try:
            await socket.close(code=4000, reason="Watch party expired")
        except (RuntimeError, WebSocketDisconnect, OSError):
            pass


def start_pause_timer(room_id, room):
    if room["pause_timer"] is None or room["pause_timer"].done():
        room["pause_timer"] = asyncio.create_task(expire_paused_room(room_id, room))


def cancel_pause_timer(room):
    if room["pause_timer"] is not None:
        room["pause_timer"].cancel()
        room["pause_timer"] = None

@app.post("/watch-party/create")
async def create_party(data: PartySelection):
    movie = selection(data.movie_id, data.episode)

    if movie is None:
        raise HTTPException(status_code=404, detail="Title not found")

    now = time.monotonic()
    for room_id, room in list(rooms.items()):
        if not room["members"] and now - room["active"] > 3600:
            cancel_pause_timer(room)
            del rooms[room_id]

    if len(rooms) >= 200:
        raise HTTPException(status_code=503, detail="Too many watch parties")

    room_id = token_urlsafe(12)
    host_token = token_urlsafe(32)
    rooms[room_id] = {
        "host_token": host_token,
        "members": {},
        "movie": movie,
        "playback": {"position": 0, "playing": False, "revision": 0},
        "updated": now,
        "active": now,
        "messages": [],
        "pause_timer": None
    }

    start_pause_timer(room_id, rooms[room_id])

    return {"id": room_id, "host_token": host_token}

@app.get("/watch-party")
def watch_party(request: Request, id: str):
    if id not in rooms:
        raise HTTPException(status_code=404, detail="Watch party not found or expired")

    return templates.TemplateResponse(request=request, name="watch_party.html", context={
        "party_id": id,
        "movies": sorted(db_cache, key=lambda movie: movie["title"].lower())
    })

@app.websocket("/watch-party/ws/{room_id}")
async def party_socket(socket: WebSocket, room_id: str):
    room = rooms.get(room_id)

    if room is None or len(room["members"]) >= 30:
        await socket.close(code=1008)
        return

    await socket.accept()

    try:
        join = await asyncio.wait_for(socket.receive_json(), timeout=15)
        if not isinstance(join, dict) or join.get("type") != "join":
            await socket.close(code=1008)
            return

        if rooms.get(room_id) is not room:
            await socket.close(code=4000, reason="Watch party expired")
            return

        if len(room["members"]) >= 30:
            await socket.close(code=1008)
            return

        name = str(join.get("name", "")).strip()[:24] or "Guest"
        host = join.get("host_token") == room["host_token"]
        member = {"id": token_urlsafe(9), "name": name, "host": host}
        room["members"][socket] = member

        await socket.send_json({
            "type": "welcome",
            "you": member,
            "movie": room["movie"],
            "playback": playback(room),
            "messages": room["messages"]
        })
        await send_members(room)

        last_message = 0
        last_playback = 0
        while True:
            data = await socket.receive_json()
            if rooms.get(room_id) is not room:
                break
            if not isinstance(data, dict):
                continue

            now = time.monotonic()
            room["active"] = now

            if data.get("type") == "chat" and now - last_message >= 0.4:
                text = str(data.get("text", "")).strip()[:500]
                if not text:
                    continue

                last_message = now
                reply = next((message for message in room["messages"] if message["id"] == data.get("reply_to")), None)
                message = {
                    "id": token_urlsafe(9),
                    "name": name,
                    "text": text,
                    "reply": {"name": reply["name"], "text": reply["text"]} if reply else None
                }
                room["messages"].append(message)
                room["messages"] = room["messages"][-100:]
                await broadcast(room, {"type": "chat", "message": message})

            elif data.get("type") == "movie" and host:
                try:
                    choice = PartySelection.model_validate(data)
                except (ValueError, TypeError):
                    continue

                movie = selection(choice.movie_id, choice.episode)
                if movie is None:
                    continue

                room["movie"] = movie
                room["playback"] = {"position": 0, "playing": False, "revision": room["playback"]["revision"] + 1}
                room["updated"] = now
                start_pause_timer(room_id, room)
                await broadcast(room, {"type": "movie", "movie": movie, "playback": playback(room)})

            elif data.get("type") == "playback" and now - last_playback >= 0.1:
                # Ignore events from an iframe that is still on the previous title.
                if data.get("movie_id") != room["movie"]["id"] or data.get("episode") != room["movie"]["episode"]:
                    continue

                action = data.get("action")
                if action not in ("play", "pause", "seek", "time") or (action == "time" and not host):
                    continue

                try:
                    position = float(data.get("position"))
                except (TypeError, ValueError):
                    continue

                if not math.isfinite(position) or not 0 <= position <= 86400:
                    continue

                last_playback = now
                state = playback(room)
                state["position"] = position
                if action == "play":
                    state["playing"] = True
                elif action == "pause":
                    state["playing"] = False

                state["revision"] += 1
                room["playback"] = state
                room["updated"] = now

                if state["playing"]:
                    cancel_pause_timer(room)
                else:
                    start_pause_timer(room_id, room)

                await broadcast(room, {"type": "playback", "playback": state, "from": member["id"], "action": action, "movie": room["movie"]})

    except (WebSocketDisconnect, RuntimeError, ValueError, OSError, asyncio.TimeoutError):
        pass
    finally:
        room["members"].pop(socket, None)
        room["active"] = time.monotonic()

        if rooms.get(room_id) is room:
            if not room["members"] and room["playback"]["playing"]:
                state = playback(room)
                state["playing"] = False
                state["revision"] += 1
                room["playback"] = state
                room["updated"] = time.monotonic()
                start_pause_timer(room_id, room)

            await send_members(room)
