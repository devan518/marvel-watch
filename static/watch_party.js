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
let partyAccount = null;
let partyDuration = 0;
let partyProgressDirty = false;
let lastPartySave = 0;

username.value = sessionStorage.getItem("party-name-" + roomId) || "Guest-" + Math.floor(1000 + Math.random() * 9000);
accountReady.then(data => {
    partyAccount = data.user;
    if (data.user && !sessionStorage.getItem("party-name-" + roomId)) username.value = data.user.username;
});

function savePartyProgress(ended = false) {
    if (!partyAccount || !movie || !playerReady || (!partyProgressDirty && !ended)) return;
    partyProgressDirty = false;
    lastPartySave = Date.now();
    const savedMovieId = movie.id;
    const update = {episode: movie.episode || 1, position: playerTime, duration: partyDuration};
    if (ended && movie.media_type === "movie") update.watched = true;
    accountPost("/api/library/" + savedMovieId, update, true).catch(() => {
        if (movie?.id === savedMovieId) partyProgressDirty = true;
    });
}

setInterval(() => savePartyProgress(), 10000);
window.addEventListener("pagehide", () => savePartyProgress());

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
    savePartyProgress();
    movie = selection;
    playback = state;
    receivedAt = Date.now();
    playerReady = false;
    playerTime = 0;
    partyDuration = 0;
    partyProgressDirty = false;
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
        if (typeof info === "number" && Number.isFinite(info)) {
            if (Math.abs(playerTime - info) > 0.25) partyProgressDirty = true;
            playerTime = info;
        }
    }
    if (action === "duration" && typeof info === "number" && Number.isFinite(info)) partyDuration = info;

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

    if (action === "pause" && Date.now() - lastPartySave > 1000) savePartyProgress();
    if (action === "ended") savePartyProgress(true);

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
            document.querySelector("#question-button").hidden = !member.host;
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
        } else if (data.type === "reaction") {
            showReaction(data);
        } else if (data.type === "question") {
            showQuestion(data);
        } else if (data.type === "closed") {
            roomClosed = true;
            connectionStatus.textContent = data.reason;
        }
    };

    socket.onclose = event => {
        savePartyProgress();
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

const reactionPicker = document.querySelector("#reaction-picker");
document.querySelector("#reaction-button").onclick = () => reactionPicker.hidden = !reactionPicker.hidden;
reactionPicker.querySelectorAll("button").forEach(button => {
    button.onclick = () => {
        send({type: "reaction", emoji: button.dataset.emoji});
        reactionPicker.hidden = true;
    };
});

function showReaction(data) {
    const reaction = document.createElement("div");
    reaction.className = "floating-reaction";
    const emoji = document.createElement("span");
    emoji.textContent = data.emoji;
    const name = document.createElement("small");
    name.textContent = data.name;
    reaction.append(emoji, name);
    const overlay = document.querySelector("#reaction-overlay");
    overlay.appendChild(reaction);
    while (overlay.children.length > 8) overlay.firstElementChild.remove();
    setTimeout(() => reaction.remove(), 3000);
}

const questionForm = document.querySelector("#question-form");
document.querySelector("#question-button").onclick = () => questionForm.hidden = !questionForm.hidden;
questionForm.onsubmit = event => {
    event.preventDefault();
    send({type: "question", text: document.querySelector("#question-text").value,
        options: Array.from(document.querySelectorAll(".question-option")).map(input => input.value),
        correct: Number(document.querySelector("#correct-option").value)});
    questionForm.reset();
    questionForm.hidden = true;
};

document.querySelector("#close-question").onclick = () => send({type: "close-question"});

function showQuestion(data) {
    document.querySelector("#question-panel").hidden = false;
    document.querySelector("#question-heading").textContent = data.text;
    const answers = document.querySelector("#question-answers");
    const results = document.querySelector("#question-results");
    const status = document.querySelector("#question-status");
    answers.replaceChildren();
    results.replaceChildren();

    data.options.forEach((option, index) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "question-answer";
        button.textContent = option;
        button.disabled = member.host || data.closed || data.answered !== null;
        if (data.answered === index || (member.host && data.correct === index)) button.classList.add("selected-answer");
        button.onclick = () => send({type: "answer", id: data.id, answer: index});
        answers.appendChild(button);
    });

    if (member.host) {
        const count = data.results.filter(result => result.answer !== null).length;
        status.textContent = count + " / " + data.total + " viewers answered" + (data.closed ? " · Closed" : "");
        data.results.forEach(result => {
            const line = document.createElement("p");
            line.textContent = result.name + ": " + (result.answer === null ? "Waiting..." : data.options[result.answer] + (result.answer === data.correct ? " ✓" : " ✗"));
            results.appendChild(line);
        });
    } else {
        status.textContent = data.closed ? "Question closed" : data.answered !== null ? "Answer submitted" : "Choose an answer";
    }
    document.querySelector("#close-question").hidden = !member.host || data.closed;
}
