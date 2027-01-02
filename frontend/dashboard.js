(() => {
    if (window.openCreatorDashboardLoaded) return;
    window.openCreatorDashboardLoaded = true;

    const API = new URL("/api/dashboard", document.currentScript.src).href;
    const PLUGINS_API = new URL("/api/sbc-plugins", document.currentScript.src).href;
    const LINKS_API = new URL("/api/plugin-links", document.currentScript.src).href;
    const COMMANDS_API = new URL("/api/oc-commands", document.currentScript.src).href;
    const CREATOR_JOB_API = new URL("/api/creator-job", document.currentScript.src).href;
    const SOC_PLUGINS_API = new URL("/api/creator-plugins", document.currentScript.src).href;
    let pluginLinks = [];
    const TOUCH_API = new URL("/api/happyscreen", document.currentScript.src).href;
    const SYNC_API = new URL("/api/synchronization", document.currentScript.src).href;
    let panel;
    let refreshTimer;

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

    // ramKb: the memory of the plugin alone. ramTreeKb: what would be free without it. A second line only if it says something more.
    function ramLines(card, p) {
        card.appendChild(el("small", "oc-pl-ram", p.ramKb == null ? "RAM: not running" : `RAM ${fmtRam(p.ramKb)}`));
        if (p.ramKb == null || !(p.ramTreeKb > p.ramKb + 32)) return;
        const all = el("small", "oc-pl-ram", `RAM with its own libraries and launched programs ${fmtRam(p.ramTreeKb)}`);
        all.title = "What would be free without this plugin: its memory, that of the programs it launched, and the files only it uses. Shared libraries are not counted.";
        card.appendChild(all);
    }

    const MINE = "opencreatorsbc.local";
    // The names in the links of the plugins are only labels: the browser gets the address, no mDNS needed.
    const addresses = {};
    const keepAddresses = data => {
        const n = data?.network || {};
        if (n.creator_ip) addresses["opencreatorsoc.local"] = n.creator_ip;
        if (n.radxa_ip) addresses["opencreatorsbc.local"] = n.radxa_ip;
    };
    // The tick "local names": the names instead of the addresses, but only the names that this device really finds.
    const names = { on: false, count: 0, found: {}, tried: 0, known: false };
    const hostOf = name => (names.on && names.found[name] ? name : addresses[name]);
    const byIp = link => String(link || "").replace(/^(https?:\/\/)([^:/]+)(?=[:/]|$)/i, (all, scheme, host) => {
        const name = /^opencreators(?:oc|bc)\.local$/i.test(host) ? host.toLowerCase()
            : Object.keys(addresses).find(key => addresses[key] === host);
        return name ? scheme + (hostOf(name) || (name === MINE ? location.hostname : name)) : all;
    });

    // "switches" in the json of a plugin of the SBC: an on/off for each, kept on the board of the SBC
    function addSwitches(p, actions) {
        const all = (p.installed && Array.isArray(p.switches)) ? p.switches : [];
        const drawn = new Map();
        const draw = () => {
            for (const [one, { label, box, line }] of drawn) {
                box.checked = !!one.on;
                label.hidden = !!one.needs && !all.some(other => other.key === one.needs && other.on);
                line.hidden = label.hidden || !one.on || !one.show;
                line.textContent = String(one.show || "").replace("{ip}", addresses["opencreatorsbc.local"]
                    || (MINE === "opencreatorsbc.local" ? location.hostname : "<SBC IP>"));
            }
        };
        const save = async (one, on) => {
            const response = await fetch("/api/data/" + encodeURIComponent(one.key), {
                method: "POST", headers: { "Content-Type": "text/plain" }, body: on ? "1" : "0"
            });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            one.on = on;
        };
        for (const one of all) {
            const label = el("label", "oc-switch");
            const box = el("input");
            box.type = "checkbox";
            box.setAttribute("role", "switch");
            box.addEventListener("change", async () => {
                const on = box.checked;
                box.disabled = true;
                try {
                    // those that need this one go off with it
                    if (!on) for (const other of all) if (other.needs === one.key && other.on) await save(other, false);
                    await save(one, on);
                } catch (problem) {
                    window.alert(`Not saved: ${problem.message}`);
                }
                box.disabled = false;
                draw();
            });
            label.append(box, el("span", "oc-switch-slide"), document.createTextNode(one.label));
            const line = el("div", "oc-switch-show");
            drawn.set(one, { label, box, line });
            actions.append(label, line);
        }
        draw();
    }

    const nameList = () => [...new Set([MINE, ...Object.keys(addresses)])].sort().reverse();

    async function tryNames() {
        names.tried = Date.now();
        await Promise.all(nameList().map(async name => {
            const stop = new AbortController();
            const timer = window.setTimeout(() => stop.abort(), 5000);
            try {
                await fetch(`http://${name}:8765/api/data/local-names`, { mode: "no-cors", cache: "no-store", signal: stop.signal });
                names.found[name] = true;
            } catch (_) {
                names.found[name] = false;
            }
            window.clearTimeout(timer);
        }));
    }

    async function loadNames() {
        try {
            const response = await fetch("/api/data/local-names", { cache: "no-store" });
            if (!response.ok && response.status !== 404) return;
            const got = response.ok ? /^([01]) (\d{1,9})$/.exec((await response.json()).value) : null;
            const on = !!got && got[1] === "1";
            if (on !== names.on) { names.found = {}; names.tried = 0; }
            names.on = on;
            names.count = got ? Number(got[2]) : 0;
            names.known = true;
        } catch (_) {
            return;
        }
        drawNames();
        if (names.on && Date.now() - names.tried > (nameList().every(name => names.found[name]) ? 60000 : 8000)) {
            await tryNames();
            drawNames();
        }
    }

    function drawNames() {
        const line = document.getElementById("oc-names-row");
        if (!line) return;
        const box = line.querySelector("input");
        box.checked = names.on;
        box.disabled = !names.known;
        const said = name => (names.found[name] === undefined ? "looking for it…" : names.found[name] ? "found" : "not found, using the IP");
        line.querySelector("small").textContent = names.on
            ? nameList().map(name => `${name}: ${said(name)}`).join(" · ")
            : "Off: the links use the IP addresses.";
        relink();
    }

    const relink = () => {
        for (const link of document.querySelectorAll(".oc-plugin-link")) link.href = byIp(link.href);
    };

    function namesRow(parent) {
        const line = el("div", "oc-names-row");
        line.id = "oc-names-row";
        const label = el("label");
        const box = el("input");
        box.type = "checkbox";
        box.addEventListener("change", async () => {
            box.disabled = true;
            try {
                const response = await fetch("/api/data/local-names", {
                    method: "POST", headers: { "Content-Type": "text/plain" }, body: `${box.checked ? 1 : 0} ${names.count + 1}`
                });
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
            } catch (problem) {
                window.alert(`Not saved: ${problem.message}`);
            }
            await loadNames();
            // the two machines need some seconds to start answering
            if (names.on) for (const wait of [9000, 18000, 30000]) window.setTimeout(loadNames, wait);
        });
        label.append(box, document.createTextNode(" Try opencreatorsoc.local and opencreatorsbc.local instead of the IP addresses"));
        line.append(label, el("small"));
        parent.appendChild(line);
        drawNames();
        loadNames();
    }

    // In soc mode Klipper runs on the other side: link to its Mainsail.
    const showRemote = (info, data) => {
        if (data.soc?.mode !== "soc") return;
        const host = (addresses["opencreatorsoc.local"] && hostOf("opencreatorsoc.local")) || "opencreatorsoc.local";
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
            button.href = byIp(item.open_link);
            button.target = "_blank";
            button.rel = "noopener noreferrer";
            bar.appendChild(button);
        }
        parent.appendChild(bar);
    }

    // the author, always: from the lists or the plugin itself, else the owner of its repository
    const authorOf = p => p.author || (/github\.com[/:]([^/]+)\//.exec(p.url || p.repository || "") || [])[1] || "";

    // Where a plugin is listed: OpenCreator's catalog (official or not) comes first, "Own" is only in our list.
    const SOURCES = {
        official: ["Official", "green", "In OpenCreator's catalog, made or checked by its team"],
        unofficial: ["Unofficial", "gray", "In OpenCreator's catalog, not reviewed by its team"],
        own: ["Own", "purple", "From pappicio's own list, not in OpenCreator's catalog"]
    };
    function sourceBadge(p, badge) {
        const source = SOURCES[p.source || (p.official && p.kind !== "manager" ? "official" : "")];
        if (source) badge(source[0], source[1]).title = source[2];
    }

    const isUpToDate = p => p.installed && p.remote_reachable && !p.dirty && !(p.updates_available > 0);
    const FILTERS = [
        ["all", "All", () => true],
        ["ok", "Up to date", isUpToDate],
        ["upd", "To update", p => p.updates_available > 0 || (!p.installed && p.kind === "manager")],
        ["avail", "Available", p => !p.installed && p.kind !== "manager" && !socTwinOf(p)],
        ["dirty", "Local changes", p => p.dirty],
        ["off", "Unreachable", p => p.installed && !p.no_repo && p.remote_reachable === false],
        ["down", "Stopped", p => (p.services || []).some(x => x.state !== "running")]
    ];
    let pluginData = null;
    let pluginFilter = "all";
    let pluginBusy = false;
    let pluginMessage = "";
    let urlDraft = "";          // the URL being typed survives the 5 s refresh
    let urlCaret = null;        // caret of the URL box when the page is redrawn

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

    // Remove: keeps the plugin's saved data unless told otherwise. Resolves "remove", "remove-all" or null.
    function askRemove(name, text) {
        return new Promise(resolve => {
            const { back, box } = modal(`Remove ${name}?`);
            if (text) box.appendChild(el("p", "", text));
            const line = el("label", "oc-term-hide");
            const all = el("input");
            all.type = "checkbox";
            line.append(all, document.createTextNode(" also delete its saved settings and data"));
            box.appendChild(line);
            const actions = el("div", "oc-pl-actions");
            const add = (label, cls, value) => {
                const node = el("button", cls, label);
                node.type = "button";
                node.addEventListener("click", () => { back.remove(); resolve(value()); });
                actions.appendChild(node);
            };
            add("Remove", "oc-pl-button danger", () => all.checked ? "remove-all" : "remove");
            add("Cancel", "oc-pl-button", () => null);
            box.appendChild(actions);
        });
    }

    // User (the suggested one between brackets, unless another is typed) and password.
    // Resolves with { user, password }, or null if cancelled.
    function askLogin(title, text, where, suggested, error) {
        return new Promise(resolve => {
            const { back, box } = modal(title);
            const form = el("form", "oc-command-form");
            const lines = el("p", "", text);
            lines.style.whiteSpace = "pre-wrap";
            form.appendChild(lines);
            if (error) form.appendChild(el("p", "oc-bad", error));
            form.appendChild(el("small", "", where));
            const field = (label, type, hint, complete) => {
                const line = el("label", "oc-login-field", label);
                const input = el("input", "oc-modal-input");
                input.type = type;
                input.placeholder = hint;
                input.autocomplete = complete;
                line.appendChild(input);
                form.appendChild(line);
                return input;
            };
            const user = field(`User [${suggested}]`, "text", suggested, "off");
            user.spellcheck = false;
            user.autocapitalize = "none";
            const password = field("Password", "password", "", "current-password");
            password.required = true;
            const close = value => { back.remove(); resolve(value); };
            const actions = el("div", "oc-pl-actions");
            const ok = el("button", "oc-pl-button primary", "Confirm");
            ok.type = "submit";
            const cancel = el("button", "oc-pl-button", "Cancel");
            cancel.type = "button";
            cancel.addEventListener("click", () => close(null));
            actions.append(ok, cancel);
            form.appendChild(actions);
            form.addEventListener("submit", event => {
                event.preventDefault();
                close({ user: user.value.trim() || suggested, password: password.value });
            });
            box.appendChild(form);
            password.focus();
        });
    }

    async function postAction(path, body) {
        const response = await fetch(`${PLUGINS_API}/${path}`, {
            method: "POST",
            headers: { "X-OC-Update": "1", "Content-Type": "application/json" },
            body: JSON.stringify(body)
        });
        return response.json();
    }

    function setBusy(value, message) {
        pluginBusy = value;
        pluginMessage = message || "";
        drawPlugins();
    }

    // Install / update: asks the password, runs a job on the SBC and shows its log.
    async function runAction(title, question, path, body = {}) {
        const login = await askLogin(title, question, "Account of the SBC the Mode Monitor runs as (sudo). It is not stored.",
            pluginData?.user || "pi", "");
        if (!login) return;
        setBusy(true, `${title}…`);
        try {
            let result = await postAction(path, { ...body, ...login });
            if (result.need_force) {
                if (!window.confirm("The print state cannot be read.\nAre you sure the printer is not printing?")) {
                    setBusy(false);
                    return;
                }
                result = await postAction(path + (path.includes("?") ? "&" : "?") + "force=1", { ...body, ...login });
            }
            if (!result.success) throw new Error(result.error || "Failed");
            showJobLog(title, result.job);
        } catch (error) {
            window.alert(error.message);
            setBusy(false);
        }
    }

    // terminal output: no carriage returns or colour codes
    const cleanTerm = text => text
        .replace(/\x1b\[[0-9;?]*[A-Za-z]/g, "")
        .replace(/\x1b\][^\x07]*\x07/g, "")
        .replace(/\r+\n/g, "\n")
        .replace(/[^\n]*\r(?!\n)/g, "");

    // The job runs in a terminal on the SBC: its output shows here, answers are typed below.
    // job null: the one running on the Creator (its commands).
    function showJobLog(title, job, done) {
        const { back, box } = modal(title);
        box.classList.add("oc-term-box");
        const status = el("p", "", "Running…");
        const output = el("pre", "oc-term", "");
        const form = el("form", "oc-term-input");
        const input = el("input", "oc-modal-input");
        input.type = "text";
        input.placeholder = "answer, then Enter (an empty Enter accepts the [default])";
        input.autocomplete = "off";
        const hide = el("label", "oc-term-hide");
        const hideBox = el("input");
        hideBox.type = "checkbox";
        hideBox.addEventListener("change", () => { input.type = hideBox.checked ? "password" : "text"; input.focus(); });
        hide.append(hideBox, document.createTextNode(" hide (password)"));
        const send = el("button", "oc-pl-button primary", "Send");
        send.type = "submit";
        const ctrlc = button("Ctrl+C", "oc-pl-button danger", () => sendInput("\x03"));
        form.append(input, hide, send, ctrlc);
        let closed = false, running = true;
        const closeBtn = button("Close", "oc-pl-button", () => {
            if (running && !window.confirm(`The job is still running on the ${job ? "SBC" : "Creator"}.\nClose this window anyway? (it keeps running)`)) return;
            closed = true;
            back.remove();
            if (!job) {
                if (done) done();
                return;
            }
            setBusy(false);
            checkPlugins(false);
        });
        box.append(status, output, form, closeBtn);

        async function sendInput(text) {
            try {
                const response = await fetch(job ? `${PLUGINS_API}/job-input` : `${CREATOR_JOB_API}/input`, {
                    method: "POST",
                    headers: { "X-OC-Update": "1", "Content-Type": "application/json" },
                    body: JSON.stringify(job ? { job, text } : { text })
                });
                const result = await response.json();
                if (!result.success) status.textContent = result.error;
            } catch (error) {
                status.textContent = "Cannot send: " + error.message;
            }
        }
        form.addEventListener("submit", event => {
            event.preventDefault();
            const text = input.value;
            input.value = "";
            // a typed password is never shown: the terminal does not echo it either
            sendInput(text);
            input.focus();
        });
        input.focus();

        const deadline = Date.now() + 16 * 60000;
        const poll = async () => {
            if (closed) return;
            try {
                const response = await fetch(job ? `${PLUGINS_API}/job-status?job=${encodeURIComponent(job)}` : CREATOR_JOB_API, { cache: "no-store" });
                const result = await response.json();
                if (!result.success) throw new Error(result.error);
                const atBottom = output.scrollHeight - output.scrollTop - output.clientHeight < 40;
                output.textContent = cleanTerm(result.log);
                if (atBottom) output.scrollTop = output.scrollHeight;
                // a question waiting for an answer: the last line has no newline yet
                const last = output.textContent.split("\n").pop();
                if (/password|passphrase/i.test(last) && !hideBox.checked) { hideBox.checked = true; input.type = "password"; }
                if (!result.running) {
                    running = false;
                    form.remove();
                    status.textContent = result.exit_code === 0 ? "Completed." : `Failed (exit code ${result.exit_code ?? "unknown"}).`;
                    status.className = result.exit_code === 0 ? "oc-good" : "oc-bad";
                    return;
                }
                status.textContent = /[:?\]]\s*$/.test(last) ? "Waiting for your answer…" : "Running…";
            } catch (_) {
                // oc-plugin may be restarting this monitor: keep trying.
                status.textContent = job ? "Waiting for the monitor…" : "No answer from the Creator: trying again…";
            }
            if (Date.now() < deadline) window.setTimeout(poll, 1000);
        };
        poll();
    }

    async function checkPlugins(remote = true) {
        if (remote) setBusy(true, "Checking GitHub…");
        try {
            const response = await fetch(PLUGINS_API + (remote ? "?refresh=1" : ""), { cache: "no-store" });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            pluginData = await response.json();
            setBusy(false);
        } catch (error) {
            setBusy(false, `GitHub check failed: ${error.message}`);
        }
    }

    // The plugins the others stand on, on the two machines: first in the lists, in this order (after the plugin manager), framed
    // in blue, updated like the others, no Remove button. The others keep the order they come in, by name.
    const ESSENTIAL = ["api-server", "oc-tunneled-mode-monitor"];
    const place = p => p.kind === "manager" ? -1 : ESSENTIAL.includes(p.id) ? ESSENTIAL.indexOf(p.id) : ESSENTIAL.length;
    const essentialFirst = list => [...list].sort((a, b) => place(a) - place(b));

    function pluginCard(p) {
        const card = el("article", "oc-pl-card" + (p.highlight || ESSENTIAL.includes(p.id) ? " oc-pl-key" : ""));
        card.appendChild(el("h4", "", p.name || p.id));

        const badges = el("div", "oc-pl-badges");
        const badge = (text, color) => badges.appendChild(el("span", `oc-pl-badge ${color}`, text));
        const socTwin = socTwinOf(p);
        if (socTwin) badge(`Installed on the printer as: ${socTwin.name || socTwin.id}`, "green");
        else if (!p.installed) badge("Not installed", p.kind === "manager" ? "orange" : "blue");
        else if (p.no_repo) badge("No GitHub repo", "gray");
        else if (p.remote_reachable === null || p.remote_reachable === undefined) badge("Not checked", "gray");
        else if (!p.remote_reachable) badge("GitHub unavailable", "red");
        else if (p.updates_available > 0) badge(p.git ? `${p.updates_available} update(s)` : `Update: ${p.remote_version}`, "orange");
        else if (p.updates_available === null) badge("Installed", "green");
        else badge("Up to date", "green");
        if (p.local_ahead > 0) badge(`${p.local_ahead} local commit(s)`, "blue");
        for (const sv of p.services || []) {
            const label = { running: "Running", crashing: "Crashing", stopped: "Stopped", disabled: "Disabled" }[sv.state] || sv.state;
            const b = badges.appendChild(el("span", `oc-pl-badge ${sv.state === "running" ? "green" : sv.state === "disabled" ? "gray" : "red"}`,
                (p.services.length > 1 ? sv.name + ": " : "") + label));
            if (sv.detail) b.title = sv.detail;
        }
        if (p.dirty) badge("Local changes", "red");
        sourceBadge(p, badge);
        card.appendChild(badges);

        card.appendChild(el("p", "", p.description || ""));
        card.appendChild(el("small", "", [
            authorOf(p) && `By ${authorOf(p)}`,
            p.version && `v${p.version}`,
            p.branch,
            p.git && `Local ${(p.local_commit || "?").slice(0, 7)}`,
            p.git && `GitHub ${(p.remote_commit || "?").slice(0, 7)}`,
            p.installed && !p.git && p.kind === "plugin" && "not a git checkout"
        ].filter(Boolean).join(" · ")));
        if (p.ramKb != null) {
            ramLines(card, p);
        }
        const repo = (p.repository || "").replace(/\.git$/, "");
        if (/^https:\/\/github\.com\/[^/]+\/[^/]+\/?$/.test(repo)) {
            const link = el("a", "oc-project-link", repo);
            link.href = repo;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            card.appendChild(link);
        }
        if (!p.installed && p.note) card.appendChild(el("p", "oc-pl-note", p.note));
        if (p.error && p.installed) card.appendChild(el("p", "oc-project-warning", `GitHub: ${p.error}`));
        for (const sv of p.services || []) if (sv.state === "crashing" && sv.detail)
            card.appendChild(el("p", "oc-project-warning", `${sv.name}: ${sv.detail}`));

        const actions = el("div", "oc-pl-actions");
        if (/^https?:\/\//i.test(p.open_link || "")) {
            const open = el("a", "oc-pl-button primary oc-pl-open", "Open");
            open.href = byIp(p.open_link);
            open.target = "_blank";
            open.rel = "noopener noreferrer";
            actions.appendChild(open);
        }
        addSwitches(p, actions);
        const add = (label, cls, action) => {
            const node = button(label, cls, action);
            node.disabled = pluginBusy;
            actions.appendChild(node);
        };
        if (p.kind === "manager") {
            if (p.official) {
                // OpenCreator's own: opencreator-updater updates it
            } else if (!p.installed) {
                add("Install", "oc-pl-button primary oc-pl-inst", () => runAction(`Install ${p.name}`,
                    `Clone ${p.repository} into ~/oc-plugin-manager-for-SBC and run its install.sh (it uses sudo).`, "pm-install"));
            } else {
                if (p.updates_available > 0) add("Update", "oc-pl-button primary", () => runAction(`Update ${p.name}`,
                    "git pull, then install.sh again (it also downloads the latest oc_plugin.py).", "pm-update"));
                add(p.git ? "Reinstall" : "Install from GitHub", "oc-pl-button", () => runAction(`Reinstall ${p.name}`,
                    "Run install.sh again: downloads the latest oc_plugin.py and refreshes the boot service. Installed plugins are kept.", "pm-update"));
            }
        } else if (!p.installed) {
            if (!socTwin && pluginData?.oc_plugin) add("Install", "oc-pl-button primary oc-pl-inst", () => runAction(`Install ${p.name}`,
                `oc-plugin install ${p.repository}`, "install-url", { url: p.repository }));
        } else if (pluginData?.oc_plugin) {
            if (p.updates_available > 0) add("Update", "oc-pl-button primary", () => runAction(`Update ${p.name}`,
                `oc-plugin update ${p.id}`, "update/" + encodeURIComponent(p.id)));
            if (p.git && p.dirty)
                add("Force Update", "oc-pl-button danger", () => runAction(`Force update ${p.name}`,
                    `Discards the local changes to the tracked files of ${p.id}, then oc-plugin update. Untracked files (settings, data) are kept.`,
                    "force-update/" + encodeURIComponent(p.id)));
            if (!ESSENTIAL.includes(p.id)) add("Remove", "oc-pl-button danger", async () => {
                const action = await askRemove(p.name, "");
                if (action) runAction(`Remove ${p.name}`, `oc-plugin remove ${p.id}` +
                    (action === "remove" ? " (settings and data kept)" : ", with its settings and data"),
                    `${action}/${encodeURIComponent(p.id)}`);
            });
        }
        card.appendChild(actions);
        return card;
    }

    function drawPlugins() {
        const block = document.getElementById("oc-plugins");
        if (!block) return;
        const typing = document.activeElement && document.activeElement.id === "oc-pl-url"
            ? document.activeElement.selectionStart : urlCaret;
        urlCaret = null;
        block.replaceChildren(el("h3", "", "SBC Plugins"));

        // install any plugin by its git URL
        const intro = el("div", "oc-pl-intro");
        const form = el("form", "oc-pl-install");
        const url = el("input", "oc-modal-input");
        url.type = "url";
        url.placeholder = "https://github.com/user/plugin";
        url.required = true;
        url.value = urlDraft;
        url.id = "oc-pl-url";
        url.addEventListener("input", () => { urlDraft = url.value; });
        const go = el("button", "oc-pl-button primary oc-pl-inst", "Install");
        go.type = "submit";
        go.disabled = pluginBusy || !pluginData?.oc_plugin;
        if (!pluginData?.oc_plugin) go.title = "Install the OC plugin manager for SBC first";
        form.append(url, go);
        form.addEventListener("submit", event => {
            event.preventDefault();
            const value = url.value.trim();
            if (!/^https:\/\/[A-Za-z0-9.-]+\/[A-Za-z0-9._~\/-]+$/.test(value)) {
                window.alert("Use a git URL like https://github.com/user/plugin");
                return;
            }
            runAction("Install plugin", `oc-plugin install ${value}`, "install-url", { url: value })
                .then(() => { urlDraft = ""; });
        });
        intro.appendChild(form);
        block.appendChild(intro);
        if (typing !== null) { url.focus(); url.setSelectionRange(typing, typing); }

        const bar = el("div", "oc-pl-bar");
        const check = button("Check for updates", "oc-pl-button primary", () => checkPlugins(true));
        check.disabled = pluginBusy;
        bar.append(check, el("span", "oc-pl-message", pluginMessage || pluginData?.error || ""));
        block.appendChild(bar);

        const plugins = sbcPlugins();
        const tiles = el("div", "oc-pl-tiles");
        for (const [key, label, test] of FILTERS) {
            const tile = button("", key === pluginFilter ? "oc-pl-tile active" : "oc-pl-tile", () => {
                pluginFilter = key;
                drawPlugins();
            });
            tile.append(el("strong", "", String(plugins.filter(test).length)), el("small", "", label));
            tiles.appendChild(tile);
        }
        block.appendChild(tiles);

        const grid = el("div", "oc-pl-grid");
        const test = FILTERS.find(item => item[0] === pluginFilter)[2];
        essentialFirst(plugins.filter(test)).forEach(p => grid.appendChild(pluginCard(p)));
        block.appendChild(grid);
    }

    // ---- SOC Plugins: the ones on the Creator, through its API Server ----
    const SOC_FILTERS = [
        ["all", "All", () => true],
        ["inst", "Installed", p => p.installed],
        ["upd", "To update", p => p.update === "update"],
        ["out", "Not in catalog", p => p.installed && !p.catalog],
        ["avail", "Available", p => !p.installed && !twinOf(p)],
        ["broken", "Broken", p => p.state === "BROKEN"],
        ["down", "Stopped", p => (p.services || []).some(x => x.state !== "running")]
    ];
    let socReport = null;
    let socFilter = "all";
    let socBusy = false;
    let socMessage = "";
    let socTried = 0;
    let socDraft = "";
    let socCaret = null;

    function fmtRam(kb) {
        if (kb == null || !isFinite(kb)) return "";
        return kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb} kB`;
    }

    // Plugins made in two versions, one for each machine, of which only one is installed: SOC id -> SBC id.
    // Not here: the pairs that need both (mDNS, macro importer...).
    const TWINS = {
        "oc-wled": "oc-tunneled-wled",
        "oc-spaghetti": "oc-tunneled-spaghetti",
        "opencreator_notifier": "oc-tunneled-notifier",
        "opencreator_power_manager": "oc-tunneled-power-manager",
        "oc-cfg-sync": "oc-tunneled-cfg-sync",
        "display-manager": "oc-tunneled-display-manager",
        "oc-midi": "oc-tunneled-midi",
        "oc-jukebox": "oc-tunneled-jukebox",
        "oc-wireguard": "oc-tunneled-wireguard"
    };
    // the version on the SBC of a plugin that is not on the printer, if it is installed there
    const twinOf = p => !p.installed && Object.hasOwn(TWINS, p.id)
        ? (pluginData?.plugins || []).find(x => x.id === TWINS[p.id] && x.installed) : undefined;
    // the other way round: the version on the printer of a plugin that is not on the SBC
    const socTwinOf = p => p.installed ? undefined
        : (socReport?.plugins || []).find(x => x.installed && Object.hasOwn(TWINS, x.id) && TWINS[x.id] === p.id);
    // the plugins on the SBC, then the ones that can be installed there
    const sbcPlugins = () => [...(pluginData?.plugins || []), ...(pluginData?.available || [])];

    function socCard(plugin) {
        const essential = ESSENTIAL.includes(plugin.id);
        const card = el("article", "oc-pl-card" + (essential ? " oc-pl-key" : ""));
        const twin = twinOf(plugin);
        const badges = el("div", "oc-pl-badges");
        const badge = (text, color) =>
            badges.appendChild(el("span", `oc-pl-badge ${color}`, text));
        if (!plugin.installed) {
            if (twin) badge(`Installed on the SBC as: ${twin.name || twin.id}`, "green");
            else badge("Not installed", "blue");
            sourceBadge(plugin, badge);
            if (plugin.compatible === false)
                badge(`Only ${(plugin.modes || "").replace(/"/g, "").replace(/sbc/, "tunneled")}`, "gray");
        } else {
            badge(plugin.state, plugin.state === "BROKEN" ? "red"
                : plugin.state === "enabled" ? "green" : "gray");
            sourceBadge(plugin, badge);
            if (!plugin.catalog) badge("Not in catalog", "orange");
            if (plugin.otherOrigin) badge("Different origin", "orange");
            if (plugin.update === "ok") badge("Up to date", "green");
            if (plugin.update === "update") badge("Update available", "orange");
            if (plugin.update === "ahead") badge("Local ahead", "blue");
            if (plugin.update === "unknown") badge("Cannot check", "gray");
            if (plugin.dirty) badge("Modified locally", "red");
            for (const sv of plugin.services || []) {
                const label = { running: "Running", crashing: "Crashing", stopped: "Stopped", disabled: "Disabled" }[sv.state] || sv.state;
                const b = badge((plugin.services.length > 1 ? sv.name + ": " : "") + label,
                    sv.state === "running" ? "green" : sv.state === "disabled" ? "gray" : "red");
                if (sv.detail) b.title = sv.detail;
            }
        }
        card.appendChild(el("h4", "", plugin.name));
        card.appendChild(badges);
        card.appendChild(el("p", "", plugin.description || ""));
        card.appendChild(el("small", "", plugin.installed
            ? [plugin.id, `v${plugin.version}`, plugin.commit].filter(Boolean).join(" · ")
            : plugin.id));
        if (authorOf(plugin)) card.appendChild(el("small", "", `By ${authorOf(plugin)}`));
        card.appendChild(el("small", "", plugin.url || "Local only"));
        if (plugin.installed) {
            ramLines(card, plugin);
            for (const sv of plugin.services || []) if (sv.state === "crashing" && sv.detail)
                card.appendChild(el("p", "oc-pl-warning", `${sv.name}: ${sv.detail}`));
        }
        const actions = el("div", "oc-pl-actions");
        const link = byIp(plugin.open_link || (twin && twin.open_link));
        if (/^https?:\/\//i.test(link)) {
            const open = el("a", "oc-pl-button primary oc-pl-open", "Open");
            open.href = link;
            open.target = "_blank";
            open.rel = "noopener noreferrer";
            actions.appendChild(open);
        }
        const add = (label, cls, title, question, body) => {
            const b = el("button", cls, label);
            b.type = "button";
            b.disabled = socBusy;
            b.addEventListener("click", () => runSoc(title, question, body));
            actions.appendChild(b);
        };
        if (!plugin.installed && plugin.note) card.appendChild(el("p", "oc-pl-note", plugin.note));
        if (!plugin.installed) {
            if (plugin.compatible !== false && !twin) add("Install", "oc-pl-button primary oc-pl-inst", `Install ${plugin.name}`, `oc-plugin install ${plugin.own ? plugin.url : plugin.id}`,
                { action: "install", id: plugin.id });
        } else {
            if (plugin.update === "update")
                add("Update", "oc-pl-button primary", `Update ${plugin.name}`, `oc-plugin update ${plugin.id}`,
                    { action: "update", id: plugin.id });
            if (plugin.dirty)
                add("Force Update", "oc-pl-button danger", `Force update ${plugin.name}`,
                    `Discards the local changes to the tracked files of ${plugin.id}, then oc-plugin update. Untracked files (settings, data) are kept.`,
                    { action: "force-update", id: plugin.id });
            const remove = el("button", "oc-pl-button danger", "Remove");
            remove.type = "button";
            remove.disabled = socBusy;
            remove.addEventListener("click", async () => {
                const action = await askRemove(plugin.name, "");
                if (action) runSoc(`Remove ${plugin.name}`, `oc-plugin remove ${plugin.id}` +
                    (action === "remove" ? " (settings and data kept)" : ", with its settings and data"), { action, id: plugin.id });
            });
            if (!essential) actions.appendChild(remove);
        }
        if (actions.childNodes.length) card.appendChild(actions);
        return card;
    }

    function drawSoc() {
        const block = document.getElementById("oc-soc-plugins");
        if (!block) return;
        const typing = document.activeElement && document.activeElement.id === "oc-soc-url"
            ? document.activeElement.selectionStart : socCaret;
        socCaret = null;
        block.replaceChildren(el("h3", "", "SOC Plugins"));

        const bar = el("div", "oc-pl-bar");
        for (const [label, check] of [["↻ Reload", false], ["Check for updates", true]]) {
            const node = button(label, check ? "oc-pl-button primary" : "oc-pl-button", () => loadSoc(check));
            node.disabled = socBusy;
            bar.appendChild(node);
        }
        bar.appendChild(el("span", "oc-pl-message", socMessage));
        block.appendChild(bar);
        if (!socReport) {
            // never linked, and nobody answers: an SBC that was there before the printer
            if (!socBusy && socTried && pluginData?.printer_linked === false) {
                const line = el("div", "oc-no-sbc");
                const add = button("+ Add printer", "oc-pl-button primary", () => runAction("Add printer",
                    "A Creator 5 with OpenCreator, on and on the same network, with SSH on.\n\n" +
                    "First the login of this SBC. Then, in the next window, IP address, user and password of the printer are asked once: the API Server is " +
                    "installed there, the two are linked and nothing is asked any more.", "add-printer"));
                add.disabled = pluginBusy;
                line.append(add, el("small", "", "No printer found. If there is one, check that it is on and connected."));
                block.appendChild(line);
            }
            return;
        }

        const form = el("form", "oc-pl-install");
        const url = el("input", "oc-modal-input");
        url.type = "url";
        url.id = "oc-soc-url";
        url.placeholder = "https://github.com/user/plugin";
        url.required = true;
        url.value = socDraft;
        url.addEventListener("input", () => { socDraft = url.value; });
        const go = el("button", "oc-pl-button primary oc-pl-inst", "Install on the SOC");
        go.type = "submit";
        go.disabled = socBusy;
        form.append(url, go);
        form.addEventListener("submit", async event => {
            event.preventDefault();
            const value = url.value.trim();
            if (!/^https:\/\/[A-Za-z0-9.-]+\/[A-Za-z0-9._~\/-]+$/.test(value)) {
                window.alert("Use a git URL like https://github.com/user/plugin");
                return;
            }
            if (await runSoc("Install plugin on the SOC", `oc-plugin install ${value}`, { action: "install-url", url: value })) socDraft = "";
        });
        block.appendChild(form);
        if (typing !== null) { url.focus(); url.setSelectionRange(typing, typing); }

        const tiles = el("div", "oc-pl-tiles");
        for (const [key, label, test] of SOC_FILTERS) {
            const tile = button("", key === socFilter ? "oc-pl-tile active" : "oc-pl-tile", () => {
                socFilter = key;
                drawSoc();
            });
            const count = key === "upd" && !socReport.checked ? "?" : socReport.plugins.filter(test).length;
            tile.append(el("strong", "", String(count)), el("small", "", label));
            tiles.appendChild(tile);
        }
        block.appendChild(tiles);

        const grid = el("div", "oc-pl-grid");
        const test = SOC_FILTERS.find(item => item[0] === socFilter)[2];
        essentialFirst(socReport.plugins.filter(test)).forEach(plugin => grid.appendChild(socCard(plugin)));
        block.appendChild(grid);
    }

    async function loadSoc(check) {
        if (socBusy) return;
        socBusy = true;
        socTried = Date.now();
        socMessage = check ? "Checking repositories…" : "Loading…";
        drawSoc();
        try {
            const response = await fetch(SOC_PLUGINS_API + (check ? "?check=1" : ""), { cache: "no-store" });
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
            socReport = data;
            socMessage = data.catalogOk ? "" : "Catalog not readable";
        } catch (error) {
            socMessage = `API Server on the Creator: ${error.message}`;
        }
        socBusy = false;
        drawSoc();
        drawPlugins();       // which ones are on the printer
    }

    // Plugins are installed and removed only with the Creator's SSH account; updates just ask to confirm.
    let socUser = "opencreator";
    // Asks the login until it is right (or cancelled: null), then returns the server's answer.
    async function postWithLogin(title, text, action, post) {
        const updating = action === "update" || action === "force-update";
        if (updating && !window.confirm(text)) return null;
        let error = "", force = {};
        for (;;) {
            const login = updating ? {} : await askLogin(title, text, "SSH account of the Creator (SOC). It is not stored.", socUser, error);
            if (!login) return null;
            if (login.user) socUser = login.user;       // suggested again next time
            let result = await post({ ...login, ...force });
            if (result.need_force) {
                if (!window.confirm("The print state cannot be read.\nAre you sure the printer is not printing?")) return null;
                force = { force: "1" };
                result = await post({ ...login, ...force });
            }
            if (updating || !result.need_login) return result;
            error = result.error;
        }
    }

    // true if the job was started
    async function runSoc(title, question, body) {
        const post = async extra => {
            const response = await fetch(CREATOR_JOB_API, {
                method: "POST",
                headers: { "X-OC-Update": "1", "Content-Type": "application/json" },
                body: JSON.stringify({ ...body, ...extra })
            });
            return response.json();
        };
        const self = body.id === "api-server"
            ? "\n\nThis is the API Server itself: it stops until the end, so answers cannot be passed on in the meantime." : "";
        try {
            const result = await postWithLogin(title, question + self, body.action, post);
            if (!result) return false;
            const again = !result.success && /still running/.test(result.error || "");
            if (!result.success && !again) throw new Error(result.error || "Failed");
            showJobLog(again ? "Running job" : title, null, () => loadSoc(false));
            return !again;
        } catch (error) {
            window.alert(error.message);
            return false;
        }
    }

    function renderSocPlugins(parent) {
        section(parent, "SOC Plugins").id = "oc-soc-plugins";
        drawSoc();
        // the Creator may be off: asked again now and then
        if (!socReport && !socBusy && Date.now() - socTried > 20000) loadSoc(false);
    }

    function renderPlugins(parent, data) {
        // keep the GitHub results while the dashboard refreshes every 5 s
        if (data && !pluginBusy) pluginData = data;
        section(parent, "SBC Plugins").id = "oc-plugins";
        drawPlugins();
    }

    // ---- OpenCreator's commands (startup/commands on the Creator) ----
    let commands = null;         // null: not loaded yet
    let commandsMode = "";

    async function loadCommands(mode) {
        commandsMode = mode;
        try {
            const response = await fetch(COMMANDS_API, { cache: "no-store" });
            commands = response.ok ? (await response.json()).commands || [] : [];
        } catch (_) {
            commands = [];
            commandsMode = "";   // asked again at the next refresh
        }
        const block = document.getElementById("oc-commands");
        if (block) drawCommands(block);
    }

    function drawCommands(block) {
        const shown = (commands || []).filter(command => command.available);
        block.replaceChildren();
        if (!shown.length) return;
        block.appendChild(el("h4", "", "OpenCreator commands"));
        const actions = el("div", "oc-control-actions");
        for (const command of shown) {
            const node = el("button", "oc-control-button", command.title);
            node.type = "button";
            node.disabled = !command.enabled;
            node.title = command.description || command.name;
            node.addEventListener("click", () => askCommand(command));
            actions.appendChild(node);
        }
        block.appendChild(actions);
        const off = shown.filter(command => !command.enabled).map(command => `"${command.name}"`);
        if (off.length) block.appendChild(el("p", "oc-commands-note",
            `New commands are off. To allow them, in api-server.json on the Creator: "enabled_commands": [${off.join(", ")}]`));
    }

    function renderCommands(parent, mode) {
        const block = el("div", "oc-commands");
        block.id = "oc-commands";
        parent.appendChild(block);
        drawCommands(block);
        if (commands === null || commandsMode !== mode) loadCommands(mode);
    }

    // What it does, its parameters, Run or Cancel.
    function askCommand(command) {
        const { back, box } = modal(command.title);
        const form = el("form", "oc-command-form");
        if (command.description) form.appendChild(el("p", "", command.description));
        form.appendChild(el("small", "", command.name + (command.usage ? ` - usage: ${command.usage}` : "")));
        let select = null, input = null;
        if (command.params.length) {
            select = el("select", "oc-modal-input");
            for (const param of command.params) {
                const option = el("option", "", param.label);
                option.value = param.value;
                select.appendChild(option);
            }
            if (command.free) {
                const option = el("option", "", "Other…");
                option.value = "\u0000";
                select.appendChild(option);
            }
            form.appendChild(select);
        }
        if (command.free) {
            input = el("input", "oc-modal-input");
            input.type = "text";
            input.maxLength = 190;
            input.placeholder = command.free;
            input.autocomplete = "off";
            // choices of a usage line such as: name [on | off]
            const words = [...new Set((command.usage.match(/\[[^\]]*\|[^\]]*\]/g) || [])
                .flatMap(part => part.slice(1, -1).split("|")).map(word => word.replace(/[[\]]/g, "").trim())
                .filter(word => /^[\w.:=+-]+$/.test(word)))];
            if (words.length) {
                const list = el("datalist");
                list.id = "oc-command-words";
                for (const word of words) list.appendChild(el("option", "", word));
                input.setAttribute("list", list.id);
                form.appendChild(list);
            }
            form.appendChild(input);
            if (select) {
                const other = () => { input.hidden = select.value !== "\u0000"; };
                select.addEventListener("change", other);
                other();
            }
        }
        const buttons = el("div", "oc-pl-actions");
        const cancel = el("button", "oc-pl-button", "Cancel");
        cancel.type = "button";
        cancel.addEventListener("click", () => back.remove());
        const run = el("button", "oc-pl-button primary", "Run");
        run.type = "submit";
        buttons.append(run, cancel);
        form.appendChild(buttons);
        form.addEventListener("submit", async event => {
            event.preventDefault();
            const chosen = select && select.value !== "\u0000"
                ? command.params.find(param => param.value === select.value) : null;
            const args = (chosen ? chosen.value : input ? input.value : "").trim();
            const danger = (chosen && chosen.danger) || command.params.some(param => param.danger && args.split(/\s+/).includes(param.value));
            if (danger && !window.confirm(`${command.title} ${args}\n\nThis cannot be undone. Are you sure?`)) return;
            back.remove();
            await runCommand(command, args);
        });
        box.appendChild(form);
        (input && !input.hidden ? input : run).focus();
    }

    function showText(title, text) {
        const { back, box } = modal(title);
        box.append(el("pre", "oc-term", text), button("Close", "oc-pl-button", () => back.remove()));
    }

    async function runCommand(command, args) {
        const post = async body => {
            const response = await fetch(`${COMMANDS_API}/run`, {
                method: "POST",
                headers: { "X-OC-Update": "1", "Content-Type": "application/json" },
                body: JSON.stringify(body)
            });
            return response.json();
        };
        try {
            let result = await post({ name: command.name, args });
            if (result.need_force) {
                if (!window.confirm("The print state cannot be read.\nAre you sure the printer is not printing?")) return;
                result = await post({ name: command.name, args, force: "1" });
            }
            if (!result.success && /still running/.test(result.error || "")) {
                showJobLog("Running job", null);
                return;
            }
            if (!result.success) throw new Error(result.error || "Failed");
            // a command of the SBC has already finished, and says how it went
            if (result.output) showText(command.title, result.output);
            else showJobLog(command.title, null);
        } catch (error) {
            window.alert(`${command.title}: ${error.message}`);
        }
    }

    const askScreen = what => fetch(`/api/screen/${what}`, { method: "POST", cache: "no-store" });

    // 256 MB only. The printer does it by itself, switching to another screen first: here it is only followed
    let removingHelix = false;
    function helixButton(on) {
        const button = el("button", "oc-control-button oc-remove-helix", removingHelix ? "Uninstalling Helix…" : "Uninstall Helix to free RAM");
        button.type = "button";
        button.title = "This printer has 256 MB of memory: HelixScreen is not recommended on it";
        button.disabled = removingHelix;
        button.addEventListener("click", async () => {
            if (!window.confirm("Uninstall HelixScreen from the printer?" + (on ? "\nThe screen switches to HappyScreen first." : ""))) return;
            removingHelix = true;
            button.disabled = true;
            button.textContent = "Uninstalling Helix…";
            try {
                let response = await askScreen("remove-helix");
                let result = await response.json();
                if (!response.ok || !result.success) throw new Error(result.error || result.stderr || `HTTP ${response.status}`);
                for (let i = 0; i < 80; i++) {
                    await new Promise(done => window.setTimeout(done, 3000));
                    response = await askScreen("status");
                    result = await response.json();
                    let now = null;
                    try { now = JSON.parse(result.stdout || result.message); } catch { continue; }
                    if (now.busy) continue;
                    if (/not removed/.test(now.last)) throw new Error(now.last);
                    break;
                }
            } catch (error) {
                window.alert(`HelixScreen not uninstalled: ${error.message}`);
            }
            removingHelix = false;
            await refresh();
        });
        return button;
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
        // in SoC mode there is nothing to go back from; in tunneled mode always, also when the cable is broken
        if (data.soc.mode !== "soc") actions.appendChild(goSoc);

        const currentScreen = String(data.creator.screen || "").toLowerCase();

        // with 256 MB of memory HelixScreen only if the user has installed it all the same
        for (const screen of data.creator.small_memory && !data.creator.helix ? ["grumpy", "happy"] : ["grumpy", "helix", "happy"]) {
            const label = {
                grumpy: "Switch to Grumpy",
                helix: "Switch to Helix",
                happy: "Switch to Happy"
            }[screen];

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

        if (data.creator.small_memory && data.creator.helix) actions.appendChild(helixButton(currentScreen === "helix"));
        controls.appendChild(actions);
        renderCommands(controls, data.soc.mode);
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

    // Without the SBC on the USB cable there is nothing to compare or to copy: only what the printer counted.
    function renderCounters(parent, data) {
        const block = section(parent, "Counters");
        const creator = data?.creator || data || {};
        const card = (title, values) => {
            const node = el("div", "oc-sync-card");
            node.appendChild(el("h4", "", title));
            if (!values.length) row(node, "Creator 5", "Unavailable", "bad");
            for (const [label, value] of values) row(node, label, value);
            block.appendChild(node);
        };
        const tools = parseToolchanges(creator.toolchanges);
        card("Toolchanges", tools ? ["TOTAL", "T0", "T1", "T2", "T3"].map(key => [key, String(tools[key] ?? "—")]) : []);
        const hours = creator.nozzle_hours || {};
        card("Nozzle Hours", [0, 1, 2, 3].filter(i => Number.isFinite(hours[`nozzle_seconds_t${i}`]))
            .map(i => [`T${i}`, `${(hours[`nozzle_seconds_t${i}`] / 3600).toFixed(2)} h`]));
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

    // The page "Creator + SBC" on the touchscreen: there or not, and what is on it. Saved at once.
    // It is the setting of the API Server, the same one in SoC and in tunneled mode: this only passes it on.
    // The Dashboard is drawn again every few seconds: this keeps what it knew, and changes only when something did.
    let touchPage = null;
    let touchProblem = "Loading…";
    let touchBusy = false;

    async function loadTouch(change) {
        if (touchBusy && !change) return;
        touchBusy = true;
        const before = JSON.stringify([touchPage, touchProblem]);
        try {
            const response = await fetch(TOUCH_API, change ? {
                method: "POST",
                headers: { "X-OC-Update": "1", "Content-Type": "application/json" },
                body: JSON.stringify(change)
            } : { cache: "no-store" });
            const page = await response.json();
            if (response.status === 404) throw new Error("update api-server on the Creator, 1.27.0 or later");
            if (!response.ok) throw new Error(page.error || `HTTP ${response.status}`);
            touchPage = page;
            touchProblem = "";
        } catch (error) {
            if (!change) touchPage = null;
            touchProblem = `Not available: ${error.message}`;
        }
        touchBusy = false;
        if (change || JSON.stringify([touchPage, touchProblem]) !== before) drawTouch();
        if (change) window.setTimeout(() => loadTouch(), 3000);
    }

    function drawTouch() {
        const block = document.getElementById("oc-touch");
        if (!block) return;
        const page = touchPage;
        const card = el("article", "oc-sync-card");
        card.appendChild(el("h4", "", "Page \"Creator + SBC\" on the touchscreen"));
        const tick = (text, checked, action) => {
            const line = el("label", "oc-row oc-touch-row");
            const box = el("input");
            box.type = "checkbox";
            box.checked = checked;
            box.addEventListener("change", () => { box.disabled = true; loadTouch(action(box.checked)); });
            line.append(box, el("span", "", text));
            card.appendChild(line);
        };
        if (page) {
            tick("Add to HappyScreen", page.on, on => ({ on }));
            for (const part of page.on ? page.parts : []) {
                tick(part.text, page.items.includes(part.id), on => {
                    const others = page.items.filter(id => id !== part.id);
                    return { items: on ? [...others, part.id] : others };
                });
            }
        }
        card.appendChild(el("p", "oc-pl-message", touchProblem || (page.on
            ? `On the touchscreen: Settings, HappyPlugins. ${page.note || ""}` : "No page on the touchscreen.")));
        block.replaceChildren(el("h3", "", "HappyScreen"), card);
    }

    // Who may open this page from another network (VPN, VLAN): a list, changed with the password
    async function openNetworks() {
        let draft, error = "";
        try {
            const response = await fetch("/api/networks", { cache: "no-store" });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const now = await response.json();
            draft = now.networks.join("\n");
        } catch (problem) {
            window.alert(`Unable to read the allowed networks: ${problem.message}`);
            return;
        }
        for (;;) {
            const text = await new Promise(resolve => {
                const { back, box } = modal("Allowed networks");
                const form = el("form", "oc-command-form");
                const note = el("p", "", "This page answers only to the local networks. Add here the other ones that may use it.\n\nOne per line: 100.64.0.0/10 (Tailscale), 10.8.0.0/24 (a VPN), 192.168.50.0/24 (another VLAN), or a single address. The printer has its own list, on its page.\n\nWhoever is on these networks can use this page like someone at home. Never open the port 8765 on your router.");
                note.style.whiteSpace = "pre-wrap";
                form.appendChild(note);
                if (error) form.appendChild(el("p", "oc-bad", error));
                const area = el("textarea", "oc-modal-input");
                area.rows = 5;
                area.spellcheck = false;
                area.placeholder = "none";
                area.value = draft;
                area.setAttribute("aria-label", "Allowed networks");
                form.appendChild(area);
                const close = value => { back.remove(); resolve(value); };
                const actions = el("div", "oc-pl-actions");
                const ok = el("button", "oc-pl-button primary", "Save");
                ok.type = "submit";
                const cancel = el("button", "oc-pl-button", "Cancel");
                cancel.type = "button";
                cancel.addEventListener("click", () => close(null));
                actions.append(ok, cancel);
                form.appendChild(actions);
                form.addEventListener("submit", event => { event.preventDefault(); close(area.value); });
                box.appendChild(form);
                area.focus();
            });
            if (text === null) return;
            draft = text;
            error = "";
            let wrong = "", answer;
            do {
                const login = await askLogin("Allowed networks", draft.trim() || "No other network.", "SSH account of the SBC. It is not stored.", pluginData?.user || "pi", wrong);
                if (!login) return;
                try {
                    const response = await fetch("/api/networks", {
                        method: "POST",
                        headers: { "X-OC-Update": "1", "Content-Type": "application/json" },
                        body: JSON.stringify({ ...login, networks: draft.trim().split(/[\s,;]+/).join(" ") })
                    });
                    answer = await response.json();
                } catch (problem) {
                    answer = { success: false, error: problem.message };
                }
                wrong = !answer.success && /password|user /i.test(answer.error || "") ? answer.error : "";
            } while (wrong);
            if (answer.success) return;
            error = answer.error || "Not saved";
        }
    }

    function networksRow(parent) {
        const line = el("div", "oc-row");
        line.appendChild(el("span", "oc-label", "Access from other networks"));
        const open = el("button", "oc-pl-button", "Allowed networks");
        open.type = "button";
        open.addEventListener("click", openNetworks);
        line.appendChild(open);
        parent.appendChild(line);
    }

    function render(data, pluginsData, syncData, pluginLinks) {
        keepAddresses(data);
        const content = document.getElementById("oc-dashboard-content");
        const active = document.activeElement;
        urlCaret = active && active.id === "oc-pl-url" ? active.selectionStart : null;
        socCaret = active && active.id === "oc-soc-url" ? active.selectionStart : null;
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
            "SBC IP:",
            addresses.radxa_ip || "Unavailable",
            addresses.radxa_ip ? "good" : "bad",
            "oc-sbc-row"
        );

        row(
            info,
            "SOC IP:",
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
        networksRow(info);
        namesRow(info);

        renderControls(printer, data);
        // only with a tunneled mode to keep up with: an SBC that only runs plugins has no counters of its own
        if (data.soc.mode === "tunneled" || data.creator.usb !== false) renderSynchronization(content, syncData);
        else renderCounters(content, syncData);
        section(content, "HappyScreen").id = "oc-touch";
        drawTouch();
        loadTouch();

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

        renderPlugins(content, pluginsData);
        renderSocPlugins(content);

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
                fetch(PLUGINS_API, { cache: "no-store" }),
                fetch(SYNC_API, { cache: "no-store" })
            ]);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const data = await response.json();
            let projects = { plugins: [], error: null };
            if (projectsResponse.ok) {
                projects = await projectsResponse.json();
            } else {
                projects.error = `Plugins API HTTP ${projectsResponse.status}`;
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
