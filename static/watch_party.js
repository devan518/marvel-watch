const roomId = document.querySelector(".party-page").dataset.id;
const joinForm = document.querySelector("#join-form");
const username = document.querySelector("#username");
const partyRoom = document.querySelector("#party-room");
const connectionStatus = document.querySelector("#connection-status");
const player = document.querySelector("#party-player");
const syncStatus = document.querySelector("#sync-status");
const moviePicker = document.querySelector("#movie-picker");
const movieSelect = document.querySelector("#movie-select");
const chatMessages = document.querySelector("#chat-messages");
const chatInput = document.querySelector("#chat-input");
const origin = "https://bingeapi.st";

let socket;
let member;
let movie;
let playback;
let receivedAt = 0;
let playerReady = false;
let playerTime = 0;
let playerPlaying = false;
let ignoreUntil = 0;
let lastHeartbeat = 0;
let replyTo = null;
let roomClosed = false;

username.value = sessionStorage.getItem("party-name-" + roomId) || "Guest-" + Math.floor(1000 + Math.random() * 9000);

function send(message) {
    if (socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify(message));
    }
}

function command(command, value) {
    player.contentWindow.postMessage({source: "bingeapi_player_command", command, value}, origin);
}

function applyPlayback(force = false) {
    if (!playerReady || !playback) return;

    const target = playback.position + (playback.playing ? (Date.now() - receivedAt) / 1000 : 0);
    const seek = force || Math.abs(playerTime - target) > 2.5;

    if (seek || playback.playing !== playerPlaying) {
        ignoreUntil = Date.now() + 2000;
    }

    if (seek) command("seek", target);
    if (playback.playing !== playerPlaying || force) {
        command(playback.playing ? "play" : "pause");
    }

    syncStatus.textContent = "Synced to the party";
}

function updatePlayback(state, force = false) {
    if (playback && state.revision < playback.revision) return;

    playback = state;
    receivedAt = Date.now();
    applyPlayback(force);
}

function loadMovie(selection, state) {
    movie = selection;
    playback = state;
    receivedAt = Date.now();
    playerReady = false;
    playerTime = 0;
    playerPlaying = false;
    ignoreUntil = 0;
    syncStatus.textContent = "Waiting for player...";

    document.querySelector("#movie-title").textContent = movie.title + (movie.episode ? " · Episode " + movie.episode : "");

    let path = "/embed/movie/" + movie.imdb_id;
    if (movie.media_type === "series") {
        path = "/embed/tv/" + movie.imdb_id + "/" + movie.season + "/" + movie.episode;
    }

    player.src = origin + path + "?sub_lang=eng&sub_os=1&color=3b82f6&bg=5675a9&right_click=0&autoplay=0&resume=0&episodes=0&next=0&autonext=0";
    movieSelect.value = movie.id;
    document.querySelector("#movie-episode").value = movie.episode || 1;
    updateMoviePicker();
}

function playerEvent(action) {
    if (!movie || Date.now() < ignoreUntil) return;

    send({type: "playback", action, position: playerTime, movie_id: movie.id, episode: movie.episode});
}

window.addEventListener("message", event => {
    if (event.origin !== origin || event.source !== player.contentWindow || event.data?.source !== "bingeapi_player") return;

    const {event: action, info} = event.data;

    if (action === "time" || action === "seek") {
        if (typeof info === "number" && Number.isFinite(info)) playerTime = info;
    }

    if (action === "play") playerPlaying = true;
    if (action === "pause" || action === "ended") playerPlaying = false;

    if (!playerReady && ["time", "duration", "play", "pause"].includes(action)) {
        playerReady = true;
        if (action === "play" && !playback.playing && playback.position === 0) {
            playerEvent("play");
        } else {
            applyPlayback();
        }
        return;
    }

    if (!playerReady) return;

    if (["seek", "play", "pause"].includes(action)) playerEvent(action);
    if (action === "ended") playerEvent("pause");

    if (action === "time" && member?.host && playerPlaying && Date.now() - lastHeartbeat > 5000) {
        lastHeartbeat = Date.now();
        playerEvent("time");
    }

    if (action === "error") syncStatus.textContent = "Player unavailable. Try resyncing when it loads.";
});

function clearReply() {
    replyTo = null;
    document.querySelector("#reply-preview").hidden = true;
}

function addMessage(message) {
    const item = document.createElement("div");
    item.className = "chat-message";

    const name = document.createElement("strong");
    name.textContent = message.name;
    item.appendChild(name);

    if (message.reply) {
        const preview = document.createElement("blockquote");
        preview.textContent = message.reply.name + ": " + message.reply.text;
        item.appendChild(preview);
    }

    const text = document.createElement("p");
    text.textContent = message.text;
    item.appendChild(text);

    const reply = document.createElement("button");
    reply.type = "button";
    reply.textContent = "Reply";
    reply.onclick = () => {
        replyTo = message.id;
        document.querySelector("#reply-text").textContent = "Replying to " + message.name + ": " + message.text;
        document.querySelector("#reply-preview").hidden = false;
        chatInput.focus();
    };
    item.appendChild(reply);

    chatMessages.appendChild(item);
    while (chatMessages.children.length > 100) chatMessages.firstElementChild.remove();
    chatMessages.scrollTop = chatMessages.scrollHeight;
}

function connect() {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(protocol + "//" + location.host + "/watch-party/ws/" + encodeURIComponent(roomId));
    connectionStatus.textContent = "Connecting...";

    socket.onopen = () => {
        send({type: "join", name: username.value.trim(), host_token: sessionStorage.getItem("party-host-" + roomId)});
    };

    socket.onmessage = event => {
        const data = JSON.parse(event.data);

        if (data.type === "welcome") {
            member = data.you;
            joinForm.hidden = true;
            partyRoom.hidden = false;
            document.querySelector("#change-movie").hidden = !member.host;
            connectionStatus.textContent = "Connected as " + member.name + (member.host ? " (host)" : "");
            chatMessages.replaceChildren();
            data.messages.forEach(addMessage);
            loadMovie(data.movie, data.playback);
        } else if (data.type === "members") {
            document.querySelector("#member-count").textContent = data.members.length + " watching";
            document.querySelector("#member-list").textContent = data.members.map(person => person.name + (person.host ? " (host)" : "")).join(", ");
        } else if (data.type === "movie") {
            loadMovie(data.movie, data.playback);
        } else if (data.type === "playback") {
            if (data.movie.id !== movie?.id || data.movie.episode !== movie?.episode) return;

            if (data.from === member?.id) {
                playback = data.playback;
                receivedAt = Date.now();
            } else {
                updatePlayback(data.playback, data.action === "seek");
            }
        } else if (data.type === "chat") {
            addMessage(data.message);
        } else if (data.type === "closed") {
            roomClosed = true;
            connectionStatus.textContent = data.reason;
        }
    };

    socket.onclose = event => {
        if (roomClosed || event.code === 4000) {
            connectionStatus.textContent = "Watch party closed after 10 minutes of paused playback.";
            joinForm.hidden = true;
            document.querySelector("#invite").hidden = true;
        } else {
            connectionStatus.textContent = "Disconnected — join again to reconnect";
            joinForm.hidden = false;
        }
        partyRoom.hidden = true;
        playerReady = false;
        player.src = "about:blank";
        joinForm.querySelector("button").disabled = false;
    };
}

joinForm.onsubmit = event => {
    event.preventDefault();
    if (!username.value.trim()) return;

    sessionStorage.setItem("party-name-" + roomId, username.value.trim());
    joinForm.querySelector("button").disabled = true;
    connect();
};

document.querySelector("#invite").onclick = async function () {
    try {
        await navigator.clipboard.writeText(location.origin + "/watch-party?id=" + roomId);
        this.textContent = "Link copied!";
    } catch {
        prompt("Copy this invite link:", location.origin + "/watch-party?id=" + roomId);
    }
};

document.querySelector("#change-movie").onclick = () => {
    moviePicker.hidden = !moviePicker.hidden;
};

function updateMoviePicker() {
    document.querySelector("#episode-label").hidden = movieSelect.selectedOptions[0]?.dataset.type !== "series";
}

movieSelect.onchange = updateMoviePicker;
document.querySelector("#movie-search").oninput = function () {
    const query = this.value.toLowerCase().trim();
    Array.from(movieSelect.options).forEach(option => {
        option.hidden = !option.textContent.toLowerCase().includes(query);
    });
    const first = Array.from(movieSelect.options).find(option => !option.hidden);
    movieSelect.value = first?.value || "";
    updateMoviePicker();
};

moviePicker.onsubmit = event => {
    event.preventDefault();
    if (!movieSelect.value) return;

    send({type: "movie", movie_id: Number(movieSelect.value), episode: Number(document.querySelector("#movie-episode").value) || 1});
    moviePicker.hidden = true;
};

document.querySelector("#resync").onclick = () => applyPlayback(true);
document.querySelector("#cancel-reply").onclick = clearReply;
document.querySelector("#chat-form").onsubmit = event => {
    event.preventDefault();
    if (!chatInput.value.trim()) return;

    send({type: "chat", text: chatInput.value, reply_to: replyTo});
    chatInput.value = "";
    clearReply();
};
