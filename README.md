# Marvel Watch

Marvel movie and series site with synchronized watch parties and live chat.

## Features

- Marvel catalog organized by phase with instant title search.
- Season and episode selection for series.
- Responsive embedded player.
- Anonymous watch parties with shareable links, playback synchronization, live chat and replies.
- Host-controlled movie and episode selection for the room.

## Getting started

Install Python, then run these commands from the project folder:

```sh
pip install -r requirements.txt
uvicorn main:app --reload
```

Open http://127.0.0.1:8000 in your browser.

## Watch parties

Open a title, select **Start watch party**, and choose a temporary username. Copy the invite link and share it with friends. The app uses WebSockets to synchronize playback and chat in real time.

Rooms are stored in server memory. Restarting the server clears existing rooms and their chat history. Run with a single worker for shared room state.

For remote testing, install Cloudflared and run a second terminal:

```sh
cloudflared tunnel --url http://127.0.0.1:8000
```

Use the temporary HTTPS URL printed by Cloudflared. Only expose content and services you are authorized to share.

## About

Built with FastAPI, Jinja, SQLite, JavaScript, HTML and CSS. The database contains catalog metadata, not video files. The player uses an external iframe, and playback availability depends on that provider. Stream only content for which you have the appropriate rights.

This is an independent fan project and is not affiliated with Marvel or Disney.
