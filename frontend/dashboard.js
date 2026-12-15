(() => {
    if (window.openCreatorDashboardLoaded) return;
    window.openCreatorDashboardLoaded = true;

    const API = new URL("/api/dashboard", document.currentScript.src).href;
    const PROJECTS_API = new URL("/api/custom-projects", document.currentScript.src).href;
    const LINKS_API = new URL("/api/plugin-links", document.currentScript.src).href;
    let pluginLinks = [];
    const SYNC_API = new URL("/api/synchronization", document.currentScript.src).href;
    let panel;
    let refreshTimer;
    const forceUpdateProjects = new Set();

    const el = (tag, cls, value) => {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (value !== undefined) node.textContent = value;
        return node;
    };

    const section = (parent, title) => {
        const block = el("section", "oc-section");
        block.appendChild(el("h3", "", title));
        parent.appendChild(block);
        return block;
    };

    const row = (parent, label, value, state, extraClass) => {
        const line = el("div", "oc-row");
        if (extraClass) line.classList.add(extraClass);
        const labelNode = el("span", "oc-label", label);
        if (extraClass === "oc-sbc-row") {
            const match = /^(SBC|SOC) name: (.+) - IP:$/.exec(label);
            if (match) {
                labelNode.replaceChildren(
                    document.createTextNode(match[1] + " name: "),
                    el("span", "oc-sbc-hostname", match[2]),
                    document.createTextNode(" - IP:")
                );
            }
        }
        line.appendChild(labelNode);
        const result = el("span", "oc-value", value);
        if (state) result.classList.add("oc-" + state);
        line.appendChild(result);
        parent.appendChild(line);
    };

    const printState = print => {
        const state = print?.state || "Unknown";
        return ["printing", "paused"].includes(state) && Number.isFinite(print.progress)
            ? `${state} (${Math.floor(print.progress * 100)}%)`
            : state;
    };

    // In soc mode Klipper runs on the other side: link to its Mainsail.
    const showRemote = (info, data) => {
        if (data.soc?.mode !== "soc") return;
        const host = data.network?.creator_hostname || "opencreatorsoc.local";
        for (const line of info.querySelectorAll("[data-remote] .oc-value")) {
            const link = el("a", "", "On SoC ↗");
            link.href = `${window.location.protocol}//${host}/`;
            link.target = "_blank";
            link.rel = "noopener";
            link.title = "Open the On SoC Mainsail";
            link.style.color = "inherit";
            line.className = "oc-value oc-good";
            line.replaceChildren(link);
        }
    };

    const temperature = value =>
        value && Number.isFinite(value.temperature)
            ? `${value.temperature.toFixed(1)} °C`
            : "Unavailable";

    function createPanel() {
        const panel = el("main", "oc-panel");
        const content = el("div", "oc-content");

        content.id = "oc-dashboard-content";
        content.appendChild(el("p", "oc-loading", "Loading dashboard…"));

        panel.appendChild(content);
        document.body.appendChild(panel);
    }



    function renderPluginLinks(parent, plugins) {
        const links = (plugins || []).filter(
            item => /^https?:\/\//i.test(item.open_link || "")
        );
        if (!links.length) return;

        // Not a <section>: the page layout counts sections by position.
        const bar = el("nav", "oc-plugin-links");
        for (const item of links) {
            const button = el(
                "a",
                item.source === "local"
                    ? "oc-plugin-link oc-plugin-link-local"
                    : "oc-plugin-link",
                item.name || item.id
            );
            button.href = item.open_link;
            button.target = "_blank";
            button.rel = "noopener noreferrer";
            bar.appendChild(button);
        }
        parent.appendChild(bar);
    }

    const FILTERS = [
        ["all", "All", () => true],
        ["ok", "Up to date", p => p.remote_reachable && !p.dirty && !(p.updates_available > 0)],
        ["upd", "To update", p => p.updates_available > 0],
        ["dirty", "Local changes", p => p.dirty],
        ["off", "Unreachable", p => !p.remote_reachable]
    ];
    let projectData = null;
    let projectFilter = "all";
    let projectBusy = false;
    let projectMessage = "";

    const button = (label, cls, action) => {
        const node = el("button", cls, label);
        node.type = "button";
        node.addEventListener("click", action);
        return node;
    };

    function modal(title) {
        const back = el("div", "oc-modal");
        const box = el("div", "oc-modal-box");
        box.appendChild(el("strong", "", title));
        back.appendChild(box);
        document.body.appendChild(back);
        return { back, box };
    }

    // Resolves with the password, or null if cancelled.
    function askPassword(title, text) {
        return new Promise(resolve => {
            const { back, box } = modal(title);
            const form = el("form", "oc-modal-form");
            form.appendChild(el("p", "", text));
            const input = el("input", "oc-modal-input");
            input.type = "password";
            input.placeholder = "sudo password of the SBC (Raspberry) user";
            input.autocomplete = "current-password";
            input.required = true;
            form.appendChild(input);

            const close = value => {
                back.remove();
                resolve(value);
            };
            const actions = el("div", "oc-modal-actions");
            actions.appendChild(button("Cancel", "oc-pl-button", () => close(null)));
            const ok = el("button", "oc-pl-button primary", "Confirm");
            ok.type = "submit";
            actions.appendChild(ok);
            form.appendChild(actions);
            form.addEventListener("submit", event => {
                event.preventDefault();
                close(input.value);
            });
            box.appendChild(form);
            input.focus();
        });
    }

    async function postProject(url, password) {
        const response = await fetch(url, {
            method: "POST",
            headers: { "X-OC-Update": "1", "Content-Type": "application/json" },
            body: JSON.stringify({ password })
        });
        return response.json();
    }

    function setBusy(value, message) {
        projectBusy = value;
        projectMessage = message || "";
        drawProjects();
    }

    async function updateProject(project, force = false) {
        const label = force ? "Force Update" : "Update";
        const password = await askPassword(`${label} ${project.name}`, force
            ? "This discards local tracked changes and local commits. Untracked files are preserved."
            : "Update this project from GitHub?");
        if (password === null) return;

        setBusy(true, `${label}: ${project.name}…`);
        try {
            const url = `${PROJECTS_API}/update/${encodeURIComponent(project.id)}${force ? "?force=1" : ""}`;
            const result = await postProject(url, password);
            if (!result.success) throw new Error(result.error || "Update failed");

            if (result.restart_failed?.length) {
                window.alert("Restart by hand: " + result.restart_failed.join(", "));
            }
            if (result.install_needed) {
                window.alert(project.install
                    ? "The install script changed: press Install."
                    : "install.sh changed: run it by hand over SSH.");
            }
            setBusy(true, result.restart ? "Restarting…" : "Updated.");
            window.setTimeout(() => window.location.reload(), result.restart ? 15000 : 1000);
        } catch (error) {
            window.alert(error.message);
            setBusy(false);
        }
    }

    async function installProject(project) {
        const password = await askPassword(`Install ${project.name}`,
            `Run ${project.install} from ${project.path}?` + (project.dirty
                ? " WARNING: this folder has local changes."
                : ""));
        if (password === null) return;

        setBusy(true, `Installing ${project.name}…`);
        try {
            const url = `${PROJECTS_API}/install/${encodeURIComponent(project.id)}`;
            let result = await postProject(url, password);
            if (result.need_force) {
                if (!window.confirm("The print state cannot be read.\nAre you sure the printer is not printing?")) {
                    setBusy(false);
                    return;
                }
                result = await postProject(url + "?force=1", password);
            }
            if (!result.success) throw new Error(result.error || "Install failed");
            showInstallLog(project, result.job);
        } catch (error) {
            window.alert(error.message);
            setBusy(false);
        }
    }

    function showInstallLog(project, job) {
        const { back, box } = modal(`Install ${project.name}`);
        const status = el("p", "", "Running…");
        const output = el("pre", "", "");
        let closed = false;
        box.append(status, output, button("Close", "oc-pl-button", () => {
            closed = true;
            back.remove();
            setBusy(false);
        }));

        const deadline = Date.now() + 16 * 60000;
        const poll = async () => {
            if (closed) return;
            try {
                const response = await fetch(
                    `${PROJECTS_API}/install-status?job=${encodeURIComponent(job)}`,
                    { cache: "no-store" }
                );
                const result = await response.json();
                if (!result.success) throw new Error(result.error);
                output.textContent = result.log;
                output.scrollTop = output.scrollHeight;
                if (!result.running) {
                    status.textContent = result.exit_code === 0
                        ? "Completed."
                        : `Failed (exit code ${result.exit_code ?? "unknown"}).`;
                    status.className = result.exit_code === 0 ? "oc-good" : "oc-bad";
                    return;
                }
                status.textContent = "Running…";
            } catch (_) {
                // The monitor may be restarting itself: keep trying.
                status.textContent = "Waiting for the monitor…";
            }
            if (Date.now() < deadline) window.setTimeout(poll, 2000);
        };
        poll();
    }

    async function checkProjects() {
        setBusy(true, "Checking GitHub…");
        try {
            const response = await fetch(PROJECTS_API + "?refresh=1", { cache: "no-store" });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            projectData = await response.json();
            setBusy(false);
        } catch (error) {
            setBusy(false, `GitHub check failed: ${error.message}`);
        }
    }

    function projectCard(project) {
        const card = el("article", "oc-pl-card");
        card.appendChild(el("h4", "", project.name || project.id));

        const badges = el("div", "oc-pl-badges");
        const badge = (text, color) =>
            badges.appendChild(el("span", `oc-pl-badge ${color}`, text));
        if (!project.remote_reachable) badge("GitHub unavailable", "red");
        else if (project.updates_available > 0) badge(`${project.updates_available} update(s)`, "orange");
        else badge("Up to date", "green");
        if (project.local_ahead > 0) badge(`${project.local_ahead} local commit(s)`, "blue");
        if (project.dirty) badge("Local changes", "red");
        card.appendChild(badges);

        card.appendChild(el("p", "", project.description || ""));
        if (project.components?.length) {
            card.appendChild(el("small", "", project.components.join(" · ")));
        }
        card.appendChild(el("small", "", [
            project.author && `By ${project.author}`,
            project.branch,
            `Local ${(project.local_commit || "unknown").slice(0, 7)}`,
            `GitHub ${(project.remote_commit || "unavailable").slice(0, 7)}`
        ].filter(Boolean).join(" · ")));

        if (/^https:\/\/github\.com\/[^/]+\/[^/]+\/?$/.test(project.repository || "")) {
            const link = el("a", "oc-project-link", project.repository);
            link.href = project.repository;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            card.appendChild(link);
        }
        if (project.error) card.appendChild(el("p", "oc-project-warning", `GitHub: ${project.error}`));

        const actions = el("div", "oc-pl-actions");
        // "open_link" of the manifest: opens that address in a new tab
        if (/^https?:\/\//i.test(project.open_link || "")) {
            const open = el("a", "oc-pl-button primary", "Open");
            open.href = project.open_link;
            open.target = "_blank";
            open.rel = "noopener noreferrer";
            actions.appendChild(open);
        }
        const add = (label, cls, action) => {
            const node = button(label, cls, action);
            node.disabled = projectBusy;
            actions.appendChild(node);
        };
        if (project.remote_reachable) {
            if (project.updates_available > 0) {
                add("Update", "oc-pl-button primary", () => updateProject(project));
            }
            if (project.updates_available > 0 || project.dirty || project.local_ahead > 0) {
                add("Force Update", "oc-pl-button danger", () => updateProject(project, true));
            }
        }
        // Install only when the project is not up to date: if it were not
        // installed, it would not be on the dashboard at all.
        const upToDate = project.remote_reachable && !project.dirty &&
            !(project.updates_available > 0);
        if (project.install && !upToDate) add("Install", "oc-pl-button", () => installProject(project));
        card.appendChild(actions);
        return card;
    }

    function drawProjects() {
        const block = document.getElementById("oc-community-projects");
        if (!block) return;
        block.replaceChildren(el("h3", "", "Community Projects"));

        const bar = el("div", "oc-pl-bar");
        const check = button("Check for updates", "oc-pl-button primary", checkProjects);
        check.disabled = projectBusy;
        bar.append(check, el("span", "oc-pl-message",
            projectMessage || projectData?.error || ""));
        block.appendChild(bar);

        const projects = projectData?.projects || [];
        const tiles = el("div", "oc-pl-tiles");
        for (const [key, label, test] of FILTERS) {
            const tile = button("", key === projectFilter ? "oc-pl-tile active" : "oc-pl-tile", () => {
                projectFilter = key;
                drawProjects();
            });
            tile.append(el("strong", "", String(projects.filter(test).length)), el("small", "", label));
            tiles.appendChild(tile);
        }
        block.appendChild(tiles);

        const grid = el("div", "oc-pl-grid");
        const test = FILTERS.find(item => item[0] === projectFilter)[2];
        projects.filter(test).forEach(project => grid.appendChild(projectCard(project)));
        block.appendChild(grid);
    }

    function renderProjects(parent, data) {
        projectData = data;
        section(parent, "Community Projects").id = "oc-community-projects";
        drawProjects();
    }

    function renderControls(parent, data) {
        const controls = section(parent, "Controls");
        const actions = el("div", "oc-control-actions");

        const goSoc = el("button", "oc-control-button", "Switch to SOC");
        goSoc.type = "button";
        goSoc.disabled = data.soc.mode !== "tunneled";
        goSoc.addEventListener("click", () => {
            if (window.confirm("Switch the Creator 5 to SoC mode?")) {
                window.top.location.href = "/api/go-soc";
            }
        });
        actions.appendChild(goSoc);

        const currentScreen = String(data.creator.screen || "").toLowerCase();

        for (const screen of ["grumpy", "helix"]) {
            const label = screen === "grumpy"
                ? "Switch to Grumpy"
                : "Switch to Helix";

            const button = el("button", "oc-control-button", label);
            button.type = "button";
            button.disabled = currentScreen === screen;

            button.addEventListener("click", async () => {
                if (!window.confirm(`Switch the screen to ${screen}?`)) {
                    return;
                }

                button.disabled = true;
                try {
                    const response = await fetch(`/api/screen/${screen}`, {
                        method: "POST",
                        cache: "no-store"
                    });
                    const result = await response.json();

                    if (!response.ok || !result.success) {
                        throw new Error(result.error || `HTTP ${response.status}`);
                    }

                    await refresh();
                } catch (error) {
                    window.alert(`Screen switch failed: ${error.message}`);
                    button.disabled = false;
                }
            });

            actions.appendChild(button);
        }

        controls.appendChild(actions);
    }


    function parseToolchanges(value) {
        if (typeof value !== "string") return null;
        const result = {};
        for (const line of value.split(/\r?\n/)) {
            const match = line.match(/^\s*(Total|T[0-3])\s*:\s*(\d+)\s*$/i);
            if (match) result[match[1].toUpperCase()] = Number(match[2]);
        }
        return Object.keys(result).length ? result : null;
    }

    function decodeFile(info) {
        if (!info || info.exists !== true || typeof info.data !== "string") return null;
        try {
            const binary = atob(info.data);
            return Uint8Array.from(binary, char => char.charCodeAt(0));
        } catch {
            return null;
        }
    }

    function fileDate(info) {
        if (!Number.isFinite(info?.mtime_ns)) return "Unknown";
        return new Date(info.mtime_ns / 1e6).toLocaleString();
    }

    function calibrationDetails(filename, info) {
        const bytes = decodeFile(info);
        if (!bytes) return "File unavailable";
        const size = `${bytes.length.toLocaleString()} bytes`;
        try {
            let raw = new TextDecoder().decode(bytes);
            raw = raw.replace(/\/\*[\s\S]*?\*\//g, "");
            const data = JSON.parse(raw);

            if (filename === "extruder.json") {
                const offsets = data.offsets || {};
                const tools = ["t0", "t1", "t2", "t3"]
                    .map(key => {
                        // flat keys (t0_offset_x/y/z) or a nested "offsets" object
                        const value = offsets[key] ||
                            (data[`${key}_offset_x`] !== undefined
                                ? { x: data[`${key}_offset_x`],
                                    y: data[`${key}_offset_y`],
                                    z: data[`${key}_offset_z`] }
                                : null);
                        return value
                            ? `${key.toUpperCase()}: X ${Number(value.x).toFixed(3)}, Y ${Number(value.y).toFixed(3)}, Z ${Number(value.z).toFixed(3)}`
                            : `${key.toUpperCase()}: unavailable`;
                    });
                return [
                    size,
                    `Focal offset: ${data.focal_offset ?? "Unknown"}`,
                    `Pixel distance: ${data.pixel_distance ?? "Unknown"}`,
                    ...tools
                ].join(" · ");
            }

            return [
                size,
                ...Object.entries(data).map(([key, value]) => `${key}: ${value}`)
            ].join(" · ");
        } catch {
            return size + " · Unreadable calibration data";
        }
    }

    function renderSyncStatus(parent, status) {
        const state = status === "Synced" ? "good"
            : status === "Different" || status === "Conflict" ? "warning"
            : "bad";
        row(parent, "Sync status", status, state, "oc-status-row");
    }

    function renderSyncButton(parent, item, status, mode) {
        const button = el("button", "oc-sync-button", "Sync");
        button.type = "button";
        button.disabled = status !== "Different" || !mode;
        button.addEventListener("click", async () => {
            const direction = mode === "soc"
                ? "External Host → Creator 5"
                : "Creator 5 → External Host";

            if (!window.confirm(`Synchronize ${item}?\nDirection: ${direction}`)) return;

            button.disabled = true;
            button.textContent = "Syncing…";

            try {
                const response = await fetch(`${SYNC_API}/${item}`, {
                    method: "POST",
                    cache: "no-store"
                });
                const result = await response.json();
                if (!response.ok || result.success === false) {
                    throw new Error(result.error || `HTTP ${response.status}`);
                }
                await refresh();
            } catch (error) {
                window.alert(`Synchronization failed: ${error.message}`);
                button.disabled = false;
                button.textContent = "Retry Sync";
            }
        });
        parent.appendChild(button);
    }

    function renderSynchronization(parent, data) {
        const block = section(parent, "Data Synchronization");
        const mode = data?.mode;

        row(block, "Automatic sync", "On mode change");
        row(block, "Current direction",
            data?.sync_direction || "Unavailable",
            data?.sync_direction ? "good" : "bad");

        const external = data?.external_host || {};
        const creator = data?.creator || {};
        const creatorReachable = !!creator &&
            !creator._error && creator.success !== false;

        function itemCard(title) {
            const card = el("article", "oc-sync-card");
            card.appendChild(el("h4", "", title));
            return card;
        }

        function unavailable(card, reason) {
            renderSyncStatus(card, "Unavailable");
            card.appendChild(el("p", "oc-sync-note", reason));
        }

        function showComparison(card, status, item) {
            renderSyncStatus(card, status);
            renderSyncButton(card, item, status, mode);
        }

        function formatToolchanges(parsed) {
            return ["TOTAL", "T0", "T1", "T2", "T3"]
                .map(key => `${key}: ${parsed[key] ?? "—"}`)
                .join(" · ");
        }

        // Toolchanges
        {
            const card = itemCard("Toolchanges");
            const local = external.toolchanges;
            const remote = creator.toolchanges;
            const a = parseToolchanges(local);
            const b = creatorReachable ? parseToolchanges(remote) : null;

            // One value at a time: External Host, then Creator 5, so a
            // difference is easy to see; differing pairs are highlighted.
            for (const key of ["TOTAL", "T0", "T1", "T2", "T3"]) {
                const diff = a && b && String(a[key]) !== String(b[key]);
                if (a) row(card, `${key} · External Host`, String(a[key] ?? "—"),
                    diff ? "warning" : null, "oc-nozzle-hours-row");
                if (b) row(card, `${key} · Creator 5`, String(b[key] ?? "—"),
                    diff ? "warning" : null, "oc-nozzle-hours-row");
            }
            if (!a) row(card, "External Host", "Unavailable", "bad");
            if (!b) row(card, "Creator 5", "Unavailable", "bad");

            if (a && b) {
                const status = local.trim() === remote.trim()
                    ? "Synced" : "Different";
                showComparison(card, status, "toolchanges");
            } else {
                unavailable(card, "Comparison requires valid data from both devices.");
            }
            block.appendChild(card);
        }

        // Nozzle hours
        {
            const card = itemCard("Nozzle Hours");
            const a = external.nozzle_hours;
            const b = creatorReachable ? creator.nozzle_hours : null;
            const keys = [0, 1, 2, 3].map(i => `nozzle_seconds_t${i}`);

            const validA = a && !a._error && a.success !== false &&
                keys.every(key => Number.isFinite(a[key]));
            const validB = b && !b._error && b.success !== false &&
                keys.every(key => Number.isFinite(b[key]));

            for (let i = 0; i < 4; i++) {
                const key = keys[i];
                const diff = validA && validB && a[key] !== b[key];
                if (validA) {
                    row(card, `T${i} · External Host`,
                        `${(a[key] / 3600).toFixed(2)} h`, diff ? "warning" : null, "oc-nozzle-hours-row");
                }
                if (validB) {
                    row(card, `T${i} · Creator 5`,
                        `${(b[key] / 3600).toFixed(2)} h`, diff ? "warning" : null, "oc-nozzle-hours-row");
                }
            }

            if (!validA) row(card, "External Host", "Unavailable", "bad");
            if (!validB) row(card, "Creator 5", "Unavailable", "bad");

            if (validA && validB) {
                const equal = keys.every(key => a[key] === b[key]);
                showComparison(card, equal ? "Synced" : "Different", "nozzle_hours");
            } else {
                unavailable(card, "Comparison requires valid data from both devices.");
            }
            block.appendChild(card);
        }

        // Calibration files
        const localFirmware = external.firmware_res;
        const remoteFirmware = creatorReachable ? creator.firmware_res : null;

        const localFiles = localFirmware && !localFirmware._error &&
            localFirmware.success !== false ? localFirmware.files : null;
        const remoteFiles = remoteFirmware && !remoteFirmware._error &&
            remoteFirmware.success !== false ? remoteFirmware.files : null;

        for (const [filename, item] of [
            ["extruder.json", "extruder"],
            ["zoffset.json", "zoffset"]
        ]) {
            const card = itemCard(
                filename === "extruder.json"
                    ? "Extruder Calibration" : "Z Offset Calibration"
            );

            const a = localFiles?.[filename];
            const b = remoteFiles?.[filename];
            const validA = !!a && typeof a.exists === "boolean";
            const validB = !!b && typeof b.exists === "boolean";

            // External Host / Creator 5 one above the other for each value
            const diffPresent = validA && validB && a.exists !== b.exists;
            const dataA = validA && a.exists ? calibrationDetails(filename, a) : null;
            const dataB = validB && b.exists ? calibrationDetails(filename, b) : null;
            const diffData = dataA !== null && dataB !== null && dataA !== dataB;

            if (validA) row(card, "External Host",
                a.exists ? `Present · ${fileDate(a)}` : "Missing", diffPresent ? "warning" : null);
            else row(card, "External Host", "Unavailable", "bad");
            if (validB) row(card, "Creator 5",
                b.exists ? `Present · ${fileDate(b)}` : "Missing", diffPresent ? "warning" : null);
            else row(card, "Creator 5", "Unavailable", "bad");

            if (dataA !== null) row(card, "External Host data", dataA, diffData ? "warning" : null);
            if (dataB !== null) row(card, "Creator 5 data", dataB, diffData ? "warning" : null);

            if (validA && validB) {
                let status;

                if (!a.exists && !b.exists) {
                    status = "Synced";
                } else if (a.exists !== b.exists) {
                    status = "Different";
                } else {
                    const leftBytes = decodeFile(a);
                    const rightBytes = decodeFile(b);

                    if (!leftBytes || !rightBytes) {
                        status = "Unavailable";
                    } else {
                        const equal = leftBytes.length === rightBytes.length &&
                            leftBytes.every((value, index) =>
                                value === rightBytes[index]
                            );

                        status = equal ? "Synced"
                            : a.mtime_ns === b.mtime_ns ? "Conflict"
                            : "Different";
                    }
                }

                showComparison(card, status, item);

                if (status === "Conflict") {
                    card.appendChild(el(
                        "p", "oc-sync-note",
                        "Different contents with identical timestamps. Manual review required."
                    ));
                }
            } else {
                unavailable(card, "Comparison requires calibration metadata from both devices.");
            }

            block.appendChild(card);
        }

        if (!creatorReachable) {
            block.appendChild(el(
                "p", "oc-sync-note",
                `Creator 5 synchronization API unavailable: ${creator._error || "No valid response"}`
            ));
        }
    }

    function render(data, projectData, syncData, pluginLinks) {
        const content = document.getElementById("oc-dashboard-content");
        content.replaceChildren();

        renderPluginLinks(content, pluginLinks);
        const printer = section(content, "Printer");
        // Rows go in a card with a subtitle, like the Toolchanges card.
        const info = el("article", "oc-sync-card oc-info-card");
        info.appendChild(el("h4", "", "Infos"));
        printer.appendChild(info);
        const addresses = data.network || {};

        row(
            info,
            "SBC name: " + (addresses.radxa_hostname || "opencreatorsbc.local") + " - IP:",
            addresses.radxa_ip || "Unavailable",
            addresses.radxa_ip ? "good" : "bad",
            "oc-sbc-row"
        );

        row(
            info,
            "SOC name: " + (addresses.creator_hostname || "opencreatorsoc.local") + " - IP:",
            addresses.creator_ip || "Unavailable",
            data.creator.reachable ? "good" : "bad",
            "oc-sbc-row"
        );

        row(info, "Klipper", data.printer.connected
            ? data.printer.state : "Disconnected",
            data.printer.connected ? "good" : "bad");
        info.lastElementChild.dataset.remote = "";
        row(info, "Print state",
            printState(data.printer.print));
        info.lastElementChild.dataset.remote = "";
        showRemote(info, data);
        row(info, "Creator 5 API",
            data.creator.reachable ? "Online" : "Offline",
            data.creator.reachable ? "good" : "bad");
        row(info, "SoC mode",
            data.soc.mode || "Unavailable",
            data.soc.mode ? "good" : "bad");
        row(info, "Screen",
            data.creator.screen || "Unknown");

        renderControls(printer, data);
        renderSynchronization(content, syncData);

        const temps = section(content, "Temperatures");
        temps.classList.add("oc-flow");
        row(
            temps,
            `External Host (${data.external_host_name || "Unknown"})`,
            temperature(data.temperatures.external_host)
        );
        row(temps, "Mainboard", temperature(data.temperatures.mainboard));
        row(temps, "Toolhead", temperature(data.temperatures.toolhead));
        row(temps, "Nozzle", temperature(data.temperatures.nozzle));
        row(temps, "Bed", temperature(data.temperatures.bed));

        const mcus = section(content, "MCU boards");
        mcus.classList.add("oc-flow");
        for (const [name, info] of Object.entries(data.mcus)) {
            row(mcus, name.replace("mcu ", "").toUpperCase(),
                info.connected ? (info.chip || "Connected") : "Unavailable",
                info.connected ? "good" : "bad");
        }

        renderProjects(content, projectData);

        content.appendChild(el(
            "div", "oc-footer",
            "Local dashboard · Auto-refresh every 5 seconds"
        ));
    }

    async function refresh() {
        const content = document.getElementById("oc-dashboard-content");
        try {
            const [response, projectsResponse, syncResponse] = await Promise.all([
                fetch(API, { cache: "no-store" }),
                fetch(PROJECTS_API, { cache: "no-store" }),
                fetch(SYNC_API, { cache: "no-store" })
            ]);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const data = await response.json();
            let projects = { projects: [], error: null };
            if (projectsResponse.ok) {
                projects = await projectsResponse.json();
            } else {
                projects.error = `Projects API HTTP ${projectsResponse.status}`;
            }
            let syncData = {};
            if (syncResponse.ok) syncData = await syncResponse.json();
            else syncData = { creator: { _error: `HTTP ${syncResponse.status}` } };
            // A failure here must not break the rest of the dashboard.
            try {
                const linksResponse = await fetch(LINKS_API, { cache: "no-store" });
                if (linksResponse.ok) {
                    pluginLinks = (await linksResponse.json()).plugins || [];
                }
            } catch (error) {
                console.warn("Plugin links unavailable", error);
            }
            render(data, projects, syncData, pluginLinks);
        } catch (error) {
            content.replaceChildren(
                el("p", "oc-error", `Dashboard connection error: ${error.message}`)
            );
        }
    }

    createPanel();
    refresh();
    refreshTimer = window.setInterval(refresh, 5000);
})();
