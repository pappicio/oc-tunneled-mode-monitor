# oc-tunneled-mode-monitor

Unified monitoring and dashboard companion for the FlashForge Creator 5 and a Radxa ZERO 3W running Klipper.

> **Disclaimer**
>
> This plugin is provided "as is", without warranty of any kind, express or implied. Whoever installs or uses it does so entirely at
> their own risk and under their own full responsibility. To the maximum extent permitted by law, the author accepts no
> liability of any kind for any damage, loss or injury, direct or indirect, to the printer, to prints, to property, to data or
> to people, arising from installing it, using it or not being able to use it. By installing it you accept these terms.

The project combines the Radxa-side Klipper mode monitor and OpenCreator Dashboard in one application, one project directory, one systemd service and one HTTP server.

The Creator 5 communicates with this project through the separate OpenCreator API Server plugin.

## Architecture

### Creator 5 — OpenCreator API Server

Repository:

https://github.com/pappicio/api-server

The API Server runs on the Creator 5 and provides the printer-side communication interface.

It handles:

- Creator 5 printer mode detection.
- Switching between SoC and Tunneled modes.
- Communication with the Radxa.
- Toolchange counter synchronization.
- Nozzle usage-time synchronization.
- Radxa SoC temperature reception.
- Mode-switch wait page and automatic redirection after reboot.

Requirements:

- OpenCreator plugin environment.
- Script Runner installed and working.
- Correct Radxa IP address configured in the API Server.

The API Server stores its configuration in:

    /usr/data/opencreator/api-server.json

The configuration key for the Radxa address is:

    radxa_host

The Creator 5 API Server listens on port `8765`.

### Radxa ZERO 3W — Unified application

The Radxa project runs alongside Klipper and Moonraker.

It combines:

- Klipper mode monitoring.
- HTTP endpoints for the Creator 5.
- Toolchange counter storage and synchronization.
- Nozzle usage-time storage and synchronization.
- Firmware calibration data synchronization.
- SoC temperature transmission.
- OpenCreator Dashboard.
- OpenCreator plugins on the SBC: list, GitHub check, install and update (and the OC plugin manager for SBC itself).
- Printer screen switching controls.

The application uses:

    One project directory
    One Python process
    One systemd service
    One HTTP port: 8765

The HTTP server listens on:

    0.0.0.0:8765

The Creator 5 and Radxa use the same port number on different devices.

## Project structure

    oc-tunneled-mode-monitor/
    ├── backend/
    │   ├── plugins.py
    │   └── dashboard_server.py
    ├── frontend/
    │   ├── index.html
    │   ├── dashboard.js
    │   └── dashboard.css
    ├── integration/
    │   └── opencreator-inject.js
    ├── install.sh
    ├── uninstall.sh
    ├── klipper_mode_monitor.py
    └── README.md

The installer and application use the project directory dynamically.

## Dashboard integration

The Dashboard is integrated into the existing Mainsail and Fluidd pages through:

    integration/opencreator-inject.js

The integration script adds the OpenCreator interface to the existing printer UI.

Its Dashboard address is derived dynamically from the current browser protocol and hostname, using port `8765`.

No additional Dashboard port is required.

**The "Mode Monitor" button in Fluidd and Mainsail** (on the printer it is "API Server")**.** Nginx adds `opencreator-inject.js` to their page. The installer looks at every site of
Nginx (`sites-enabled/`, `conf.d/`) that serves Fluidd or Mainsail, and adds the lines only where they are missing; each one ends with
`# OpenCreator button`. The files are saved first in `/var/backups/opencreator-nginx/`, and they are put back if `nginx -t` refuses the
change. Uninstalling removes only those lines. The files of Mainsail, Fluidd and Moonraker are not modified.

The Dashboard is served by the same HTTP server as the Klipper mode monitor.

## Communication and synchronization

The communication flow is:

    FlashForge Creator 5
           |
           | HTTP API :8765
           |
    Radxa ZERO 3W
           |
           | Unified HTTP server :8765
           |
    ┌──────────────────────────────┐
    │ Klipper Mode Monitor         │
    │ OpenCreator Dashboard        │
    │ Synchronization API          │
    └──────────────────────────────┘
           |
           | Local data files
           |
    Klipper configuration directory

### Toolchange counters

The synchronized file is:

    ~/printer_data/config/toolchanges.txt

It stores the counters for:

- Total
- T0
- T1
- T2
- T3

### Nozzle usage time

The synchronized file is:

    ~/printer_data/config/c5_misc_variables.cfg

The synchronized variables are:

- nozzle_seconds_t0
- nozzle_seconds_t1
- nozzle_seconds_t2
- nozzle_seconds_t3

### Synchronization direction

Synchronization takes place before the mode switch and reboot.

| Requested mode | Synchronization direction |
| --- | --- |
| SoC | Radxa → Creator 5 |
| Tunneled | Creator 5 → Radxa |

The Creator 5 API Server validates received data before updating destination files.

Existing data files are backed up before modification.

### Firmware calibration

The Radxa exposes firmware calibration data through:

    GET /api/firmware_res
    POST /api/firmware_res

The Creator 5 API Server uses these endpoints to synchronize calibration files.

### Temperature

The Radxa monitor periodically sends the SoC temperature to the Creator 5 API Server through:

    /api/pitemp/

## Requirements

### Creator 5

- FlashForge Creator 5.
- OpenCreator API Server plugin.
- Script Runner plugin.
- Network connectivity to the Radxa.

### Radxa ZERO 3W

- Linux operating system.
- Klipper and Moonraker.
- Python 3.
- systemd.
- sudo permissions.
- Network connectivity to the Creator 5.

Both devices must be reachable over the network.

## Installation

### Creator 5

Install and configure the OpenCreator API Server separately:

https://github.com/pappicio/api-server

Verify that:

- Script Runner is installed and working.
- The API Server is installed and enabled.
- Its `radxa_host` configuration contains the correct Radxa IPv4 address.
- The API Server is listening on port `8765`.

The Creator 5 API Server remains a separate component.

### Radxa

As the regular Linux user (not sudo):

    oc-plugin install https://github.com/pappicio/oc-tunneled-mode-monitor

The installer:

1. Validates the existing `config.json`.
2. Checks Python syntax.
3. Checks the required sudo permissions.
4. Creates a restricted Klipper restart permission only when required.
5. Creates the systemd service definition.
6. Enables and starts the unified application.

The installer does not:

- Install Python packages or other dependencies.
- Modify Klipper configuration files.
- Modify Moonraker configuration.
- Create Klipper macros.
- Modify Mainsail or Fluidd navigation.
- Modify Nginx configuration.
- Restart Klipper.
- Overwrite the existing application configuration.

## Configuration

The configuration file on the SBC is:

    ~/printer_data/config/config.json

The folder `~/printer_data/config/klipper_mode_monitor/` of older versions is not used: the installer removes it, unless it
holds other files.

Example:

    {
        "creator_ip": "opencreatorsoc.local"
    }

The installer validates the existing configuration and preserves its contents.

The Creator 5 API Server has its own configuration:

    /usr/data/opencreator/api-server.json

It stores the Radxa address using:

    radxa_host

These configuration files belong to separate devices and applications.

## HTTP endpoints

### Radxa — Monitor

Base address:

    http://RADXA_IP:8765

Endpoints include:

- `GET /status`
- `GET /api/toolchanges`
- `POST /api/toolchanges`
- `GET /api/nozzle_hours`
- `POST /api/nozzle_hours`
- `GET /api/firmware_res`
- `POST /api/firmware_res`

### Radxa — Dashboard

The Dashboard is served by the same HTTP server.

Frontend:

- `GET /`
- `GET /index.html`
- `GET /dashboard.js`
- `GET /dashboard.css`

Dashboard API:

- `GET /api/dashboard`
- `GET /api/sbc-plugins` (`?refresh=1` checks GitHub)
- `GET /api/sbc-plugins/job-status?job=<id>`
- `POST /api/sbc-plugins/pm-install`, `pm-update` (OC plugin manager for SBC)
- `POST /api/sbc-plugins/update/<id>`, `force-update/<id>`, `install-url` (body: `{"password", "url"}`)
- `GET /api/synchronization`
- `GET /api/go-soc`
- `POST /api/synchronization/<item>`
- `POST /api/screen/grumpy`
- `POST /api/screen/helix`
- `POST /api/screen/happy`

They ask `oc-screen` of the API Server (1.31.0 or later), that switches at once or says why not (a print is running, for example).
- `GET /api/oc-commands`, `POST /api/oc-commands/run` (OpenCreator commands: in tunneled mode **Restart Klipper** and **Support zip** work on the SBC, where Klipper and its logs are; the others are run by the Creator's API Server. **OpenCreator update** and **Restart Creator** in tunneled mode need API Server 1.28.0 or later)
- `GET /api/creator-plugins` (`?check=1` looks for updates), `POST /api/creator-job` (install, update, force update, remove on the Creator, run by its API Server)
- `GET /api/creator-job`, `POST /api/creator-job/input` (output of the running command)

### Creator 5 — API Server

Base address:

    http://CREATOR_IP:8765

Relevant endpoints include:

- `GET /api/status`
- `POST /api/pitemp/`
- `GET /go_tunneled`
- `GET /go_soc`

Mode-switch endpoints belong to the Creator 5 API Server.

The API Server performs the required synchronization before changing mode and rebooting the printer.

## Network access

The Radxa HTTP server listens on all IPv4 interfaces.

Access is restricted to:

- Localhost.
- The configured Creator 5 IP address.
- Networks detected from the Radxa default-route interface.

The application detects the LAN network automatically at startup.

## Service management

Service name:

    klipper-mode-monitor.service

Check status:

    sudo systemctl status klipper-mode-monitor.service

Follow logs:

    sudo journalctl -u klipper-mode-monitor.service -f

Restart the unified application:

    sudo systemctl restart klipper-mode-monitor.service

Stop:

    sudo systemctl stop klipper-mode-monitor.service

The monitor and Dashboard run in the same process. Restarting the service restarts both components.

## Klipper restart permissions

The application runs as the regular Linux user who installs it.

When required, the installer configures this restricted passwordless command:

    /usr/bin/systemctl restart klipper.service

The permission is used by the existing monitor functionality when a Klipper restart is required.

The installer does not restart Klipper during installation.

## Data preservation

The application uses existing Klipper data files, including:

    ~/printer_data/config/toolchanges.txt
    ~/printer_data/config/c5_misc_variables.cfg

These files contain persistent printer data.

The installer does not overwrite them.

Uninstallation does not delete these files.

## Uninstallation

Run the uninstaller as the regular installation user:

    ./uninstall.sh

Confirm by typing:

    REMOVE

The uninstaller:

- Stops and disables the unified systemd service.
- Removes the project systemd service definition.
- Removes the installer-managed sudoers rule when it can be verified.
- Preserves application files.
- Preserves `config.json`.
- Preserves Klipper configuration and data files.

## Important

The Radxa unified application and the Creator 5 OpenCreator API Server are complementary components.

Both are required for the complete Creator 5 and Radxa integration, including mode switching, monitoring and data synchronization.

## Plugins section of the Dashboard

The **Plugins** section lists the real OpenCreator plugins installed on the SBC with `oc-plugin` (`~/printer_data/plugins/`). The old "Community Projects" (folders with an `oc_tunneled_component` file) are gone.

- **Available:** the tunneled plugins of `my_tunneled_plugins.json` (a file of this plugin) that are not installed yet, each with its **Install** button.
- A box for a git URL with **Install** (`oc-plugin install <url>`): any plugin repository works, yours or someone else's.
- **First card: OC plugin manager for SBC** (`oc-plugin`). Not installed: **Install** (clones https://github.com/pappicio/oc-plugin-manager-for-SBC- into `~/oc-plugin-manager-for-SBC` and runs its `install.sh`). Installed: **Update** when GitHub has new commits, **Reinstall** (runs `install.sh` again, which also downloads the latest `oc_plugin.py`).
- Then every installed plugin, by name: version, author, branch, local and GitHub commit, local changes, **Open** (`open_link`), **Update** (`oc-plugin update <id>`), **Force Update** when tracked files were changed locally (discards those changes, then updates; untracked files such as settings are kept).
- **Check for updates** checks GitHub for all of them (also once after the monitor starts). A plugin installed from a git URL is a git checkout: its commits are compared with GitHub. A plugin folder without git is checked through `repo` (or `homepage`) in its manifest, comparing the `version` with the manifest on GitHub.
- Filters: All, Up to date, To update, Available, Local changes, Unreachable, Stopped.

`my_tunneled_plugins.json` has the format of the [plugin-catalog](https://github.com/FlashForge-C5-Modding-Group/plugin-catalog): `{"plugins": [ ... ]}`, with one entry for each plugin:

```json
{
  "id": "oc-tunneled-example",
  "name": "OC Tunneled Example",
  "author": "pappicio",
  "description": "What it does.",
  "url": "https://github.com/pappicio/oc-tunneled-example.git",
  "note": "Anything to know before installing."
}
```

A plugin that is also in OpenCreator's catalog (same `id` or same repository) is listed once, as it is there. Each card says where the plugin comes from: *Official* and *Unofficial* (that catalog), *Own* (only in this file). A plugin whose version for the printer is installed on the Creator shows *Installed on the printer as* instead of the button.

Install and update ask the password of the SBC user the monitor runs as (e.g. `pi`; the dialog suggests it, and another one is refused because the jobs run as that user). It is checked with `unix_chkpwd`, then the action runs as a separate systemd unit (`oc-plugin-job`) so it survives when `oc-plugin` restarts this monitor. Blocked while printing or paused.

The Dashboard has two lists with the same buttons (Open, Update, Force Update, Remove, Install):

- **SBC Plugins**: the ones in `~/printer_data/plugins` on this host.
- **SOC Plugins**: the ones on the Creator, installed and available, through its API Server (1.35.0 or later also lists the plugins of its own `api-server_my_plugins.json`).

Nothing can be installed, updated or removed while a print is running or paused, nor while Klipper is busy (calibration, homing, any macro): these operations can restart Klipper or Moonraker. **Remove** keeps the plugin's saved data unless the box is ticked. Installing and removing ask user and password: the SBC user for SBC Plugins, an SSH account of the Creator for SOC Plugins. Updating asks them for SBC Plugins only, whose scripts need `sudo`.

The job runs **in a terminal** (a pseudo-terminal made with util-linux `script`), exactly like over SSH, and the job window **is that terminal**:

- the output shows live; when a script asks something (e.g. the IP of the Creator, SSH port, user, password) you type the answer in the line below and press Enter (an empty Enter accepts the `[default]`);
- a question that mentions a password switches the line to hidden input; the terminal does not echo passwords either, so they never appear in the output;
- **Ctrl+C** interrupts the script; **Close** leaves it running (with a warning).

`sudo` is authenticated once at the start with the password typed in the Dashboard (askpass helper reading a RAM file in `/dev/shm`, removed when the job ends), so the scripts' own `sudo` calls in that terminal don't ask again. The password is never stored.

## OpenCreator plugin (tunneled only)

`opencreator-plugin.json` declares it as `"type": "service"` (`klipper-mode-monitor.service`), `"tunneled": true`, `"soc": false`, so it can be installed with `oc-plugin` on the SBC. It can still be installed by cloning, as above.

- Runs as the installing user; every path comes from that user's `$HOME`. If the installer runs as root, set `OC_OWNER=<user>` (or use `sudo` from that user).
- First install without a `config.json` creates `~/printer_data/config/config.json` with `creator_ip` = `opencreatorsoc.local` (or `OC_CREATOR_IP`). An existing file is never changed.
- `uninstall.sh` no longer asks for confirmation; it removes the service only, leaving `config.json`, the data files and the sudoers rules.
- The Dashboard now reads `~/printer_data/config/config.json` (like the monitor) instead of the folder above the project, so the project can live anywhere (e.g. `~/printer_data/plugins/`).
- The Dashboard reads `~/printer_data/plugins/<plugin>/opencreator-plugin.json` for a valid `open_link`: each plugin gets its own link button. The scan is refreshed with the plugin-link refresh cycle.
- `tests/run.sh` installs and removes it in a throw-away HOME with stubbed `systemctl` and `sudo`.

OpenCreator copies the settings between the printer and the SBC by itself (`OC_CONFIG_SYNC`), the folders of these plugins included. Each folder belongs to one machine only, `api-server` to the printer and `mode-monitor` to the SBC: the copy on the other one is removed (here `config/api-server`, within seconds), so that it never comes back over newer files.

## Add printer

On an SBC that was set up before the printer, **SOC Plugins** has the button **+ Add printer**, only while no printer is linked and none
answers. It asks in its window the IP address, user and password of the printer, installs the API Server there and links the two machines.
The password goes to `ssh` only and is not stored. By hand: `sh scripts/add-printer.sh`.

## The RAM of a plugin

**RAM** in the card of a plugin is the memory of its program alone. **RAM with its own libraries and launched programs** is what would be
free without it: that, the memory of the programs it launched, and the files (programs, libraries) that only it uses. Python and the libraries that others use too are not counted. If a library is used by one
plugin only, it counts there, until another one uses it. On the printer the API Server counts in the same way.

## On/off switches of the plugins

A plugin of the SBC can have switches in its card of the Dashboard, here and in the one of the printer. In its `opencreator-plugin.json`:

    "switches": [
      { "key": "orca-redirect", "label": "Redirect", "show": "OrcaSlicer: http://{ip}:7126" },
      { "key": "orca-redirect-screen", "label": "HappyScreen", "needs": "orca-redirect" }
    ]

Each one writes `1` or `0` in `~/printer_data/bridge/data/<key>`, where the plugin reads it. No file means off. With `needs` a switch is there
only while the other one is on, and goes off with it. `show` is a line under the switch while it is on; `{ip}` is the address of the SBC.

## Access from other networks

This server answers only to the private networks (10.x, 172.16-31.x, 192.168.x); to anyone else it says `Access denied`, with the address it sees. For a VPN (Tailscale, WireGuard) or another VLAN: Dashboard, **Infos**, **Allowed networks**, one per line, for example `100.64.0.0/10` or `10.8.0.0/24`. It asks the same password as the plugins, and needs no restart. At most 16; outside the private ranges and `100.64.0.0/10` only up to a `/24`. The printer has its own list. By hand: `~/printer_data/mode-monitor-networks.txt`.

Whoever is on an allowed network can do everything the page does. Do not open the port 8765 on the router.

## Printers with 256 MB of memory (2.20.0)

HelixScreen is too big for them, and OpenCreator itself advises against it. On these printers it is not downloaded, unless you answer yes to "Install HelixScreen anyway?", and it is not among the buttons. Once installed it can be used, and both Dashboards have the button **Uninstall Helix to free RAM**, at the right of the screens; if it is the screen in use, HappyScreen is switched on first. If it was there before, install and update ask whether to uninstall it. Every answer is remembered. To have it after a no, on the printer: `sh /usr/data/opencreator/bridge/cmd/oc-screen get-helix`. GrumpyScreen and HappyScreen come from the OpenCreator repositories. With 512 MB nothing changes.

## Tunneled mode only with the cable (2.19.0)

The switch to tunneled mode is there only while the printer sees the SBC on its USB port: in the Dashboard, in the Mainsail menu and on the HappyScreen page of API Server. Without the cable the macro `TUNNELED_MODE` refuses too, and says why, so that the printer is never left with nobody that drives it. The comparison of the counters between the two machines follows the same rule: without the cable only the counters of the printer are shown. Connect the cable and everything is there again.

The way back to SoC mode is always there in tunneled mode, also with a broken cable.

## Names instead of addresses (2.18.0)

Dashboard, **Infos**, **Try opencreatorsoc.local and opencreatorsbc.local instead of the IP addresses**. Off by default. It is one setting for both machines: changed on one page, it is on the other in a few seconds; if the other machine is off, when it is back (the last change wins).

- On: API Server answers for `opencreatorsoc.local` and Mode Monitor for `opencreatorsbc.local`, with the address of the moment. The mDNS plugins and Avahi are not needed. They are the names of the machines: every page works with its own port, for example `http://opencreatorsbc.local:8888`.
- The buttons of the Dashboards use a name only if the device you are on finds it, else the IP. The Mainsail menu uses the names for everybody.
- Off: nothing answers, and every link is by IP. The plugins find each other by IP in both cases.
- The names stay in the local network: over a VPN or from another VLAN use the IP. With two printers on the same network, turn it on for one only.

## Address of the Creator

From OpenCreator's link (`oc-plugin link`), checked every 60 s and saved as `creator_ip` in `config.json`; else mDNS if it is there; else the saved one. The mDNS plugins are not needed. The switch of the screen (`oc-screen`) goes to the Creator through the link, signed.

## HappyScreen page (2.11.0)

The section **HappyScreen** of the Dashboard turns the **Creator + SBC** page of the printer's touchscreen on and off, and chooses what
is on it. It is the same setting as in the Dashboard of the API Server (1.27.0 or later), on the Creator: whatever you change here is
there in SoC mode too, and the other way round.

## Bridge (2.4.0): canale generico SBC <-> Creator

Specchio dell'api-server della Creator (1.17.0+). Cartelle sull'SBC: `~/printer_data/bridge/data` e `~/printer_data/bridge/cmd`.

Server (porta 8765, solo LAN):

- `POST|GET|DELETE /api/data/<chiave>`, `GET /api/data` — bacheca (chiave `[a-z0-9_-]`, max 32, valore max 4 KB)
- `POST /api/cmd/<nome>` (body -> stdin, header `X-OC-Timeout`), `GET /api/cmd` — comandi installati in `cmd/` (script eseguibili, non scrivibili da group/other)

Dalla Creator verso l'SBC: `http://localhost:8765/api/sbc/data/...` e `/api/sbc/cmd/...` (proxy dell'api-server, che risolve il nome in IP).

Dalla 2.10.7 passa alla Creator la sola lettura delle pagine dello schermo (`oc-happyscreen`, `{"pages": 0}`), per l'app Android che ha solo l'indirizzo dell'SBC.

CLI `oc-bridge` (link in `~/.local/bin`), parla con la Creator via IP:

```
oc-bridge put sbc_fan_rpm 3450000
oc-bridge get sbc_temp
oc-bridge run <nome> [-t 60] [-]     # "-" passa stdin al comando
oc-bridge list | cmds | del <chiave>
oc-bridge --local ...                # bacheca/comandi di questo SBC
```

L'IP della Creator gia' risolto e' tenuto in `~/printer_data/bridge/data/creator_ip` (rinnovato ogni 60 s), cosi' nessuna richiesta aspetta la rete.
La temperatura dell'SBC va su `/api/data/sbc_temp` (con ricaduta su `/api/pitemp` se l'api-server e' vecchio).

## Klipper sections for other plugins (2.13.0)

What a plugin of the printer needs in the Klipper of the SBC is in `~/printer_data/config/mode-monitor/`, one `<plugin>.cfg` each:
`mode-monitor.cfg` (the macros `SOC_MODE` and `SCREEN_GRUMPY`, `SCREEN_HELIX`, `SCREEN_HAPPY`) and `opencreator_notifier.cfg` come with the Mode Monitor, `oc-wled.cfg` and `oc-midi.cfg` are written by those plugins. Another plugin,
or you, can add a file of its own: it is never touched, and it is loaded at the next Klipper start. `config/mode-monitor.cfg`, linked
by `oc-plugin`, loads the folder. On the printer the API Server does the same with `config/api-server/`.

## Notifier on the printer (2.10.0)

With [opencreator_notifier](https://github.com/pappicio/opencreator_notifier) 0.11.0 or later on the printer, the Klipper
module `klippy/oc_soc_notifier.py` tells it, in tunneled mode, which macros are run on the SBC (only the ones chosen in its
page), and passes on the notifications of the plugins that call `127.0.0.1:8888`. It also includes `notifier/notifier.cfg`,
the custom macros that the notifier copies here. Without that notifier, or with `oc-tunneled-notifier` on the SBC, it does
nothing.

## What it installs or checks

The OpenCreator plugins work together, so installing or updating any of them checks that these are present on both
machines, and installs the missing ones:

| Machine | Plugin | What it is for |
|---|---|---|
| Creator 5 (SoC) | [api-server](https://github.com/pappicio/api-server) | dashboard of the Creator, SoC / tunneled switch, sync with the SBC |
| SBC | [oc-plugin manager for SBC](https://github.com/pappicio/oc-plugin-manager-for-SBC-) | `oc-plugin` on the SBC: installs and starts its plugins |
| SBC | `oc-tunneled-mode-monitor` (this plugin) | dashboard of the SBC, SoC / tunneled switch, sync with the Creator |

For itself, this plugin also installs or checks:

- `config.json` with the Creator address, the bridge folders with `oc-bridge`, the Mainsail / Fluidd button file and a limited sudo rule; removes the old systemd version

- **At install** it asks the IP address of the Creator (suggested when the two are linked), user `[opencreator]`,
  SSH port `[22]` and password.
- What is already there is updated only when its repository has a newer version; its settings stay. The password goes to `ssh` only and is not stored.
- **An update** asks for the other machine only if something is missing there or too old.
- If the other machine is off or the password is wrong, this plugin is installed all the same.
- The link of OpenCreator between the printer and the SBC ([oc-plugin link](https://opencreatorcfw.github.io/cfw/rpi-klipper/link/)), in tunneled mode only: it asks `Link the printer and the SBC? [Y/n]` once and then does it for you. The key travels over SSH only. API Server and Mode Monitor keep talking to each other in their own way, with or without the link. Later, from the plugin folder: `sh scripts/oc-link.sh --ask`; to undo it: `oc-plugin link --remove` on both.
- After the link, the plugins complete the other machine **without SSH and without a password**, in tunneled and in SoC mode (`scripts/oc_setup.py`): requests between API Server and Mode Monitor signed with the key of the link. Only plugins of github.com/pappicio, never during a print. When it is not possible (no link, or an SBC where sudo wants a password) they ask for SSH as before. `oc-plugin link --remove` ends this too.
- During a print nothing of this is installed. To run the check later, from the plugin folder: `sh scripts/oc-peer.sh`
- **Uninstalling** removes only this plugin, never the ones in the table.
