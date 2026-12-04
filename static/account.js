async function accountPost(url, data = {}, keepalive = false) {
    const response = await fetch(url, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(data),
        keepalive
    });

    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not save changes.");
    return result;
}

async function loadAccount() {
    try {
        const response = await fetch("/api/library", {cache: "no-store"});
        if (!response.ok) throw new Error("Account unavailable");
        return await response.json();
    } catch {
        return {user: null};
    }
}

const accountReady = loadAccount().then(data => {
    const name = document.querySelector("#account-name");
    const settings = document.querySelector("#settings-link");
    const login = document.querySelector("#login-link");
    const logout = document.querySelector("#logout-link");

    if (data.user && name) {
        name.textContent = data.user.username;
        name.hidden = false;
        settings.hidden = false;
        login.hidden = true;
        logout.hidden = false;
        logout.onclick = async () => {
            try {
                await accountPost("/api/logout");
                location.href = "/";
            } catch (error) {
                alert(error.message);
            }
        };
    }

    return data;
});
