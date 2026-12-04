from fastapi import FastAPI, Request, Response, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import sqlite3
from pydantic import BaseModel, Field
from secrets import token_urlsafe
import asyncio
import math
import time
import os
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit
from dotenv import load_dotenv
from supabase import create_client
from supabase.client import ClientOptions
from supabase_auth.errors import AuthApiError

load_dotenv()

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

# Accounts and personal library

class LoginDetails(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class SignupDetails(LoginDetails):
    username: str = Field(pattern=r"^[A-Za-z0-9_-]{3,24}$")
    password: str = Field(min_length=8, max_length=128)


class LibraryUpdate(BaseModel):
    in_watchlist: bool | None = None
    watched: bool | None = None
    episode: int | None = Field(default=None, ge=1, le=10000)
    position: float | None = Field(default=None, ge=0, le=86400, allow_inf_nan=False)
    duration: float | None = Field(default=None, ge=0, le=86400, allow_inf_nan=False)


class SettingsUpdate(BaseModel):
    watch_order: Literal["timeline", "phase"]


def accounts_configured():
    return bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_KEY"))


def account_client():
    if not accounts_configured():
        raise HTTPException(503, "Accounts are not configured yet")

    return create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"], options=ClientOptions(
        persist_session=False, auto_refresh_token=False, flow_type="implicit", postgrest_client_timeout=10
    ))


def protect_origin(request):
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower():
        raise HTTPException(403, "Invalid request origin")


def save_session(request, response, session):
    secure = request.url.scheme == "https" or os.getenv("RENDER") == "true"
    response.set_cookie("mw_access", session.access_token, max_age=session.expires_in, httponly=True, secure=secure, samesite="lax")
    response.set_cookie("mw_refresh", session.refresh_token, max_age=30 * 86400, httponly=True, secure=secure, samesite="lax")


def account_session(request, response):
    access = request.cookies.get("mw_access")
    refresh = request.cookies.get("mw_refresh")
    if not accounts_configured() or not (access or refresh):
        return None, None

    client = account_client()
    user = None

    if access:
        try:
            user = client.auth.get_user(access).user
        except AuthApiError:
            pass

    if user is None and refresh:
        try:
            result = client.auth.refresh_session(refresh)
            if result.session:
                access = result.session.access_token
                user = result.user
                save_session(request, response, result.session)
        except AuthApiError:
            pass

    if user is None:
        response.delete_cookie("mw_access")
        response.delete_cookie("mw_refresh")
        return None, None

    client.postgrest.auth(access)
    return client, user


def require_account(request, response):
    client, user = account_session(request, response)
    if user is None:
        raise HTTPException(401, "Please log in")
    return client, str(user.id)


@app.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="account.html", context={"signup": False})


@app.get("/signup")
def signup_page(request: Request):
    return templates.TemplateResponse(request=request, name="account.html", context={"signup": True})


@app.get("/settings")
def settings_page(request: Request):
    return templates.TemplateResponse(request=request, name="settings.html")


@app.post("/api/signup")
def signup(data: SignupDetails, request: Request, response: Response):
    protect_origin(request)
    client = account_client()
    options = {"data": {"username": data.username}}
    if request.url.hostname in ("localhost", "127.0.0.1") and request.url.port == 8000:
        options["email_redirect_to"] = f"http://{request.url.hostname}:8000/login"
    try:
        result = client.auth.sign_up({
            "email": data.email, "password": data.password,
            "options": options
        })
    except AuthApiError:
        raise HTTPException(400, "Could not sign up. Check your email, password and choose an unused username.")

    if result.session:
        save_session(request, response, result.session)
        return {"signed_in": True}
    return {"signed_in": False, "message": "Check your email to verify your account, then log in."}


@app.post("/api/login")
def login(data: LoginDetails, request: Request, response: Response):
    protect_origin(request)
    client = account_client()
    try:
        result = client.auth.sign_in_with_password({"email": data.email, "password": data.password})
    except AuthApiError:
        raise HTTPException(401, "Invalid email or password, or email is not verified.")
    if not result.session:
        raise HTTPException(401, "Could not log in")
    save_session(request, response, result.session)
    return {"signed_in": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    protect_origin(request)
    if accounts_configured():
        client = account_client()
        access = request.cookies.get("mw_access")
        refresh = request.cookies.get("mw_refresh")
        if access and refresh:
            try:
                client.auth.set_session(access, refresh)
                client.auth.sign_out({"scope": "local"})
            except AuthApiError:
                pass
    response.delete_cookie("mw_access")
    response.delete_cookie("mw_refresh")
    return {"signed_in": False}


@app.get("/api/library")
def personal_library(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    client, user = account_session(request, response)
    if user is None:
        return {"user": None, "configured": accounts_configured()}

    profile = client.table("profiles").select("username, watch_order").eq("user_id", str(user.id)).single().execute().data
    entries = client.table("library").select("*").eq("user_id", str(user.id)).order("updated_at", desc=True).execute().data
    watched = {entry["movie_id"] for entry in entries if entry["watched"]}
    ordered = sorted(db_cache, key=lambda movie: movie["timeline_order"]) if profile["watch_order"] == "timeline" else db_cache
    next_movie = next((movie["id"] for movie in ordered if movie["id"] not in watched), None)

    return {"user": profile, "library": entries, "next": next_movie}


@app.post("/api/library/{movie_id}")
def update_library(movie_id: int, data: LibraryUpdate, request: Request, response: Response):
    protect_origin(request)
    if movie_id not in catalog:
        raise HTTPException(404, "Title not found")
    client, user_id = require_account(request, response)
    values = data.model_dump(exclude_none=True)
    if "position" in values:
        values["progress_recorded"] = True
    if catalog[movie_id]["media_type"] == "movie" and "episode" in values:
        values["episode"] = 1

    if not values:
        raise HTTPException(400, "No changes supplied")

    values.update({"user_id": user_id, "movie_id": movie_id, "updated_at": datetime.now(timezone.utc).isoformat()})
    client.table("library").upsert(values, on_conflict="user_id,movie_id", default_to_null=False).execute()
    return {"ok": True}


@app.post("/api/settings")
def save_settings(data: SettingsUpdate, request: Request, response: Response):
    protect_origin(request)
    client, user_id = require_account(request, response)
    client.table("profiles").update({"watch_order": data.watch_order}).eq("user_id", user_id).execute()
    return {"ok": True}


class PartySelection(BaseModel):
    movie_id: int
    episode: int = Field(default=1, ge=1, le=10000)

rooms = {}
catalog = {movie["id"]: movie for movie in db_cache}
PARTY_PAUSE_TIMEOUT = 600
PARTY_REACTIONS = {"👍", "❤️", "😂", "😮", "👏", "🔥", "😢", "🎉"}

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


async def send_question(room):
    question = room["question"]
    if question is None:
        return

    participants = [person for person in room["members"].values() if not person["host"]]
    for socket, person in list(room["members"].items()):
        data = {"type": "question", "id": question["id"], "text": question["text"], "options": question["options"],
                "closed": question["closed"], "answered": question["answers"].get(person["id"]), "total": len(participants)}
        if person["host"]:
            data["results"] = [{"name": guest["name"], "answer": question["answers"].get(guest["id"])} for guest in participants]
            data["correct"] = question["correct"]
        try:
            await socket.send_json(data)
        except (RuntimeError, WebSocketDisconnect, OSError):
            room["members"].pop(socket, None)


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
        "pause_timer": None,
        "question": None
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
        if room["question"] is not None:
            await send_question(room)

        last_message = 0
        last_playback = 0
        last_reaction = 0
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

            elif data.get("type") == "reaction" and now - last_reaction >= 0.5:
                emoji = data.get("emoji")
                if isinstance(emoji, str) and emoji in PARTY_REACTIONS:
                    last_reaction = now
                    await broadcast(room, {"type": "reaction", "emoji": emoji, "name": name})

            elif data.get("type") == "question" and host:
                text = data.get("text")
                options = data.get("options")
                correct = data.get("correct")
                if not isinstance(text, str) or not text.strip() or len(text) > 240:
                    continue
                if not isinstance(options, list) or len(options) != 4 or any(not isinstance(option, str) or not option.strip() or len(option) > 100 for option in options):
                    continue
                if type(correct) is not int or not 0 <= correct < 4:
                    continue
                room["question"] = {"id": token_urlsafe(9), "text": text.strip(), "options": [option.strip() for option in options],
                                    "correct": correct, "answers": {}, "closed": False}
                await send_question(room)

            elif data.get("type") == "answer" and not host:
                question = room["question"]
                answer = data.get("answer")
                if question and not question["closed"] and question["id"] == data.get("id") and type(answer) is int and 0 <= answer < 4:
                    if member["id"] not in question["answers"]:
                        question["answers"][member["id"]] = answer
                        await send_question(room)

            elif data.get("type") == "close-question" and host and room["question"]:
                room["question"]["closed"] = True
                await send_question(room)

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
            if room["question"] is not None:
                await send_question(room)
