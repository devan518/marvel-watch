const watchPlayer = document.querySelector("#watch-player");
const watchStart = document.querySelector("#start-party");
const watchlistButton = document.querySelector("#add-watchlist");
const watchedButton = document.querySelector("#mark-watched");
const progressStatus = document.querySelector("#progress-status");
const watchMovieId = Number(watchStart.dataset.movieId);
const watchEpisode = Number(watchStart.dataset.episode);
const watchType = document.querySelector("#imdb-rating").dataset.type;
const watchOrigin = "https://bingeapi.st";

let watchAccount = null;
let watchEntry = {};
let currentPosition = 0;
let currentDuration = 0;
let watchReady = false;
let hasNewProgress = false;
let resumeApplied = false;
let savingProgress = false;
let pendingEnd = false;
let endedSaved = false;
let ignoreProgressUntil = 0;

function updateWatchButtons() {
    watchlistButton.textContent = watchEntry.in_watchlist ? "Remove from watchlist" : "Add to watchlist";
    watchedButton.textContent = watchEntry.watched ? "Mark unwatched" : "Mark watched";
}

function resumeWatch() {
    if (resumeApplied || !watchReady || !watchAccount) return;
    resumeApplied = true;

    if (watchEntry.progress_recorded && !watchEntry.watched && watchEntry.episode === watchEpisode && watchEntry.position > 0) {
        ignoreProgressUntil = Date.now() + 3000;
        currentPosition = watchEntry.position;
        watchPlayer.contentWindow.postMessage({source: "bingeapi_player_command", command: "seek", value: currentPosition}, watchOrigin);
    }
}

async function saveWatchProgress(force = false, ended = false, keepalive = false) {
    if (ended) pendingEnd = true;
    ended = pendingEnd;
    if (endedSaved && !ended) return;
    if (!watchAccount || !watchReady || savingProgress || (!hasNewProgress && !ended) || (!force && Date.now() < ignoreProgressUntil)) return;

    const values = {episode: watchEpisode, position: currentPosition, duration: currentDuration};
    if (ended) {
        if (watchType === "movie") {
            values.watched = true;
        } else {
            const season = Number(new URLSearchParams(location.search).get("season") || 1);
            const episodes = window.watchMetadata?.videos?.filter(video => Number(video.season) === season).map(video => Number(video.episode)).filter(Number.isFinite) || [];
            if (episodes.length && watchEpisode === Math.max(...episodes)) values.watched = true;
            else if (episodes.includes(watchEpisode + 1)) {
                values.episode = watchEpisode + 1;
                values.position = 0;
                values.duration = 0;
            }
        }
    }

    savingProgress = true;
    hasNewProgress = false;
    try {
        await accountPost("/api/library/" + watchMovieId, values, keepalive);
        if (ended) {
            pendingEnd = false;
            endedSaved = true;
        }
        Object.assign(watchEntry, values);
        updateWatchButtons();
        progressStatus.textContent = "Progress saved";
    } catch {
        hasNewProgress = true;
        progressStatus.textContent = "Could not save progress";
    } finally {
        savingProgress = false;
        if (pendingEnd && !ended) saveWatchProgress(true, true);
    }
}

accountReady.then(data => {
    watchAccount = data.user;
    if (!watchAccount) return;
    watchEntry = data.library.find(entry => entry.movie_id === watchMovieId) || {};
    watchlistButton.hidden = false;
    watchedButton.hidden = false;
    updateWatchButtons();
    resumeWatch();
});

async function changeWatchFlag(button, field) {
    if (!watchAccount) return;
    button.disabled = true;
    try {
        const value = !watchEntry[field];
        await accountPost("/api/library/" + watchMovieId, {[field]: value});
        watchEntry[field] = value;
        updateWatchButtons();
    } catch (error) {
        alert(error.message);
    } finally {
        button.disabled = false;
    }
}

watchlistButton.onclick = () => changeWatchFlag(watchlistButton, "in_watchlist");
watchedButton.onclick = () => changeWatchFlag(watchedButton, "watched");

window.addEventListener("message", event => {
    if (event.origin !== watchOrigin || event.source !== watchPlayer.contentWindow || event.data?.source !== "bingeapi_player") return;
    const {event: action, info} = event.data;
    if (action === "play") endedSaved = false;
    if (["duration", "time", "play", "pause"].includes(action)) {
        watchReady = true;
        resumeWatch();
    }
    if (action === "duration" && typeof info === "number" && Number.isFinite(info)) currentDuration = info;
    if ((action === "time" || action === "seek") && typeof info === "number" && Number.isFinite(info) && Date.now() >= ignoreProgressUntil) {
        if (Math.abs(currentPosition - info) > 0.25) hasNewProgress = true;
        currentPosition = info;
    }
    if (action === "pause" && Date.now() >= ignoreProgressUntil) saveWatchProgress(true);
    if (action === "ended") saveWatchProgress(true, true);
});

setInterval(saveWatchProgress, 10000);
window.addEventListener("pagehide", () => saveWatchProgress(true, false, true));
