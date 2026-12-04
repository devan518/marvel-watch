from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from secrets import token_urlsafe
import asyncio
import math
import time


class PartySelection(BaseModel):
    movie_id: int
    episode: int = Field(default=1, ge=1, le=10000)


def party_router(templates, movies):
    router = APIRouter()
    rooms = {}
    catalog = {movie["id"]: movie for movie in movies}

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

    @router.post("/watch-party/create")
    async def create_party(data: PartySelection):
        movie = selection(data.movie_id, data.episode)

        if movie is None:
            raise HTTPException(status_code=404, detail="Title not found")

        now = time.monotonic()
        for room_id, room in list(rooms.items()):
            if not room["members"] and now - room["active"] > 3600:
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
            "messages": []
        }

        return {"id": room_id, "host_token": host_token}

    @router.get("/watch-party")
    def watch_party(request: Request, id: str):
        if id not in rooms:
            raise HTTPException(status_code=404, detail="Watch party not found or expired")

        return templates.TemplateResponse(request=request, name="watch_party.html", context={
            "party_id": id,
            "movies": sorted(movies, key=lambda movie: movie["title"].lower())
        })

    @router.websocket("/watch-party/ws/{room_id}")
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
                    await broadcast(room, {"type": "playback", "playback": state, "from": member["id"], "action": action, "movie": room["movie"]})

        except (WebSocketDisconnect, RuntimeError, ValueError, OSError, asyncio.TimeoutError):
            pass
        finally:
            room["members"].pop(socket, None)
            room["active"] = time.monotonic()
            await send_members(room)

    return router
