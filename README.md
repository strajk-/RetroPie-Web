<h1 align="center">RetroPie-Web</h1>

<p align="center">Watch and play your RetroPie arcade from a browser: on your phone, tablet or PC, anywhere in your home network.</p>

<p align="center"><sub>An independent add-on for RetroPie, not made by the RetroPie project. Free software under the GPL-3.0.</sub></p>

<p align="center">
  <img src="docs/screenshots/panel.png" alt="The panel in a browser: a Neo Geo game live on the arcade's screen, next to a Neo Geo controller with A, B, C and D buttons" width="100%">
  <br><sub>The arcade's screen live, with a controller shaped like the console of the running game (here a Neo Geo).</sub>
</p>

<table align="center">
  <tr>
    <td><img src="docs/screenshots/cabinet-layout.png" alt="Admin Panel, Cabinet controls, step 1: the arcade's control panel drawn on screen" width="190"></td>
    <td><img src="docs/screenshots/cabinet-teach.png" alt="Cabinet controls, step 2: teaching the panel which wire is which button" width="190"></td>
    <td><img src="docs/screenshots/cabinet-assign.png" alt="Cabinet controls, step 3: the Neo Geo's A, B, C and D buttons set for player 1 and player 2" width="190"></td>
    <td><img src="docs/screenshots/retropie-menu.png" alt="Web Panel selected in EmulationStation's RetroPie menu, with its icon and description" width="190"></td>
  </tr>
  <tr>
    <td align="center"><sub>Cabinet controls 1 &middot; Layout</sub></td>
    <td align="center"><sub>Cabinet controls 2 &middot; Teach</sub></td>
    <td align="center"><sub>Cabinet controls 3 &middot; Assign</sub></td>
    <td align="center"><sub>Web Panel in the RetroPie menu</sub></td>
  </tr>
</table>

## Contents

- [What it does](#what-it-does)
- [Install](#install)
  - [1. Download](#1-download)
  - [2a. Install over the network](#2a-install-over-the-network)
  - [2b. Install with the SD card (no SSH)](#2b-install-with-the-sd-card-no-ssh)
  - [3. Sign in](#3-sign-in)
  - [Update or remove](#update-or-remove)
- [Using the panel](#using-the-panel)
- [When something goes wrong](#when-something-goes-wrong)
- [For developers](#for-developers)
  - [Folder layout](#folder-layout)
  - [How it fits together](#how-it-fits-together)
  - [Working on the panel](#working-on-the-panel)
  - [Things to keep in mind](#things-to-keep-in-mind)
- [License](#license)

## What it does

- **See the arcade's screen live**, with sound (sound needs PulseAudio or PipeWire on the arcade; the installer
  offers it).
- **Play with an on-screen controller** shaped like the console that is running (28 of them, from the Atari 2600
  to the N64), with the mouse, touch or keyboard.
- **Play with your own keyboard or gamepad**: pick which player it is and set its buttons by clicking them.
  Analog sticks work as analog sticks in games.
- **In-game buttons:** back to the menu, save and load, RetroArch menu, reset. **Speakers:** mute and volume.
- **Accounts:** administrators and regular players. Administrators also get the **Admin Panel**: users, the
  panel's name, logo and colour, and the cabinet's controls.
- **Cabinet controls:** draw the arcade's control panel, press its real buttons to teach it, then set what each
  button does, by clicking. See [docs/cabinet-controls.md](docs/cabinet-controls.md).
- **"Web Panel" in the RetroPie menu** on the arcade: shows the panel's address with a QR code, manages users.

## Install

You need a RetroPie arcade connected to the internet, and a Windows, Linux or Mac computer.

### 1. Download

Open the **[latest release](https://github.com/strajk-/RetroPie-Web/releases/latest)** and download its
`RetroPie-Web-<version>.zip` (under *Assets*). Unpack it (Windows: right-click it > *Extract All*).

Then pick **one** of the two ways below.

### 2a. Install over the network

The arcade stays where it is.

1. **On the arcade, switch on SSH** (only once). In the RetroPie menu: **RASPI-CONFIG** > **Interface Options** >
   **SSH** > **Yes**. The controller works there.
2. **On the computer, start the installer** from the unpacked folder:
   - **Windows:** double-click `install.cmd`. If Windows asks whether to run it, choose *Run*.
   - **Linux or Mac:** open a terminal in the folder and type `bash install.sh`.
3. **Answer its questions.** Sound in the stream: press Enter if unsure. The arcade's password: RetroPie's is
   `raspberry` unless you changed it (you do not see it as you type).
4. **Wait a few minutes.** The panel opens in your browser when it is done.
5. **Restart the arcade** (Start > Quit > Restart System). Then **Web Panel** is in the RetroPie menu.

### 2b. Install with the SD card (no SSH)

1. **Shut the arcade down** (Start > Quit > Shutdown System), take out its SD card and put it in your computer.
   If the computer offers to format a drive: **say no**. That part of the card is the arcade's system.
2. **Start the installer**, as in [2a](#2a-install-over-the-network) step 2. It finds the card by itself, asks
   about sound and copies the panel onto the card.
3. **Put the card back in the arcade** (Windows ejects it for you; on Linux or Mac, eject it first) and switch
   the arcade on.
4. **Wait a few minutes.** The arcade installs the panel by itself and shows its progress on the screen. At the
   end it shows the panel's address (write it down, or scan the QR code), then starts as usual.

The installer did not find the card? When it asks for the arcade's address, type the card's drive instead (for
example `E:`). Or tell it at the start: `install.cmd -SdCard E:\` (Windows), or
`bash install.sh --sd-card /media/you/bootfs` (Linux or Mac; the card's partition called `boot` or `bootfs`).

### 3. Sign in

Open the panel's address (a number like `http://192.168.1.23/`, shown at the end of the install) in a browser
on any device in the same network. Lost it? The RetroPie menu's **Web Panel** entry shows it, with a QR code to
scan with your phone.

Sign in as **`admin`** with the password **`admin`**. You are then asked to choose your own password.

**Keep the panel in your home network.** It uses plain HTTP, and whoever signs in controls the arcade: never
make it reachable from the internet (no port forwarding on your router). Give other people their own account
(Admin Panel > Users), as regular users unless they should change settings.

### Update or remove

- **Update:** download the ZIP of the [latest release](https://github.com/strajk-/RetroPie-Web/releases/latest)
  and run the installer again, either way. Accounts and settings stay.
- **Remove:** with the project folder on the arcade, `sudo ./install.sh --uninstall` there.
- All options: `bash install.sh --help`. What the installer changes, and what was tested where:
  [docs/pi-setup.md](docs/pi-setup.md).

## Using the panel

**Accounts.** Each account is an **administrator** or a **regular user**. Regular users watch, play and use the
in-game buttons. Administrators also get the **Admin Panel** button: Users, Appearance and Cabinet controls. On
the Users page they add people (with a password, or a one-time password that must be changed at the first
sign-in), change roles, reset passwords and remove accounts. Everyone can change their own password in the
account menu. Changing a password signs that account out everywhere.

**Appearance.** Administrators set the panel's name, logo, tab icon and accent colour (Admin Panel >
Appearance). They show on the sign-in page, in the header and in the browser tab.

**Stream sound.** On at 50% to start with; the sound button and the volume next to it are remembered in your
browser. Some browsers only allow sound after your first click or key press on the page: it then comes on by
itself. (The arcade's own speakers are separate: *Arcade speakers* in the side bar.)

**Your own controllers.** Under *Controls*, switch each keyboard or gamepad on or off, choose its player (P1, P2
or the next free one) and set its buttons on a picture of the current console's pad. This is saved in your
browser; nothing changes on the arcade. In games both sticks are analog; the left stick also works as the
D-pad, except in N64 games.

The default keys and gamepad buttons, by their place on a Super Nintendo-style pad (each button on the panel's
drawn controller also shows its key):

| Button | Keyboard | Gamepad (Xbox names) |
|---|---|---|
| D-pad | arrow keys | D-pad, left stick |
| A (right) | X | B (right) |
| B (bottom) | Z | A (bottom) |
| X (top) | S | Y (top) |
| Y (left) | A | X (left) |
| L, R | Q, W | LB, RB |
| Select, Start | Left Shift, Enter | View, Menu |

**Signing in.** You stay signed in until the browser closes, or 30 days with "Keep me signed in". Five wrong
passwords in ten minutes block signing in from that address for a minute.

**On the arcade's command line** (SSH or a keyboard), accounts can be managed too:

```
sudo arcade-panel-passwd USERNAME [--admin|--user]   # add an account, or change its password
sudo arcade-panel-passwd --role USERNAME admin|user  # change the role
sudo arcade-panel-passwd --list                      # or --delete USERNAME
```

## When something goes wrong

- **Installed from the SD card, but no panel:** the card has a file `arcade-panel-install.log` that says why
  (usually: no internet). The arcade tries again at its next two starts.
- **Low latency stays black, the other modes work:** you probably opened the panel by a name such as
  `retropie.local`. That name can lead the browser to the arcade's IPv6 address, which the low-latency stream
  (WebRTC) cannot use; seen in Firefox. Open it by its number address instead (the RetroPie menu's **Web Panel**
  entry shows it). To keep using the name, make the arcade announce it over IPv4 only: in
  `/etc/avahi/avahi-daemon.conf` set `use-ipv6=no` and `publish-aaaa-on-ipv4=no`, then
  `sudo systemctl restart avahi-daemon`.
- **The panel's address stopped working after switching between Wi-Fi and a network cable:** the arcade usually
  gets a different address on each. The RetroPie menu's **Web Panel** entry shows the current one. The panel
  notices the change by itself; low latency works again about 10 seconds after the switch.
- **Stream frozen or black:** switch the mode at the top, or reload the page.
- **Controller does nothing:** the title of the controller card says whether it is connected.
- **EmulationStation gone, black screen:** `sudo systemctl restart getty@tty1` on the arcade brings it back.
- **Logs** on the arcade: `journalctl -u arcade-control`, `-u arcade-capture`, `-u mediamtx`, `-u caddy`.
  `curl 127.0.0.1:8890/status` shows the panel's view (connected browsers, running game).

## For developers

### Folder layout

| Path | What it is |
|---|---|
| `install.cmd`, `install.sh` | The installers: from Windows (`install.cmd` runs `tools/install.ps1`), from Linux or macOS, or on the arcade itself (`install.sh`). Over the network, or onto the SD card (then `tools/sd-card.sh` installs it when the arcade starts). |
| `pi/` | Every file the project installs on the Pi, at its real path: `pi/opt/arcade-panel/control.py` is `/opt/arcade-panel/control.py`. |
| `pi/opt/arcade-panel/www/index.html` | The whole web page (HTML, CSS, JS, controller drawings). |
| `pi/opt/arcade-panel/control.py` | Backend: sign-in, virtual gamepad, RetroArch control, audio API, MJPEG stream, game detection. |
| `pi/opt/arcade-panel/accounts.py` | The account file's format, shared by the panel, `arcade-panel-passwd` and the menu entry. |
| `pi/opt/arcade-panel/menu/` | "Web Panel" in the RetroPie menu: the program, its launcher and icon. |
| `pi/usr/local/bin/arcade-capture-run.sh` | Screen + sound capture (ffmpeg) feeding MediaMTX. |
| `pi/opt/arcade-panel/www/login.html` | The sign-in page, and choosing a new password. |
| `pi/opt/arcade-panel/www/users.html` | Users page (administrators): add and remove accounts, roles, password resets. |
| `pi/opt/arcade-panel/www/appearance.html` | Appearance page (administrators): the panel's name, logo, tab icon and accent colour. |
| `pi/opt/arcade-panel/www/admin.css` | The Admin Panel bar shared by Users, Appearance and Cabinet controls. |
| `pi/opt/arcade-panel/www/appearance.js` | Applies those on every page, the sign-in page included (served at `/auth/appearance.js`). |
| `pi/opt/arcade-panel/www/setup.html` | Cabinet controls: layout editor, teaching, button mapping. |
| `pi/opt/arcade-panel/www/platforms.js`, `platforms.css` | The console pad drawings, shared by both pages. |
| `pi/etc/caddy/Caddyfile` | Web server config: everything except the login page needs a session. |
| `pi/etc/default/arcade-panel.example` | Optional machine settings (user, display, audio output, frame rate, which controller to copy). |
| `tools/deploy.ps1`, `tools/pull.ps1` | For developing on Windows: send changes to the Pi / copy the Pi's versions back. |
| `tools/deploy.sh` | The same deploy, for Linux and macOS. |
| `docs/pi-setup.md` | What the installer sets up on the Pi, and what was tested where. |
| `docs/controller-layouts.md` | How the per-console controllers work and how to add one. |
| `docs/cabinet-controls.md` | How the cabinet controls page works and which files it changes. |
| `docs/screenshots/` | The pictures at the top of this page. |
| `LICENSE` | The GNU General Public License v3.0, under which the project is published. |
| `tools/config.example.psd1` | Template for the connection settings in `local\config.psd1`. |
| `local/` | Your machine: connection settings and private notes. Ignored by git, never shared. |

### How it fits together

```
Browser ──http :80──> Caddy ─┬─ /login, /auth/*  login page, sign-in   (public)
                             └─ everything else: forward_auth -> control.py /auth/check
                                                 (valid session cookie, or off to /login)
                                  ├─ /            static page  /opt/arcade-panel/www
                                  ├─ /ws, /api/*  control.py   127.0.0.1:8890
                                  ├─ /video/*     MediaMTX WebRTC 127.0.0.1:8889  (media on UDP/TCP 8189)
                                  └─ /hls/*       MediaMTX HLS    127.0.0.1:8888

MediaMTX path "arcade" (started on demand) -> arcade-capture.service -> ffmpeg: kmsgrab screen
                                                                         + sound (PipeWire / PulseAudio, if any)

control.py ─┬─ in the ES menus: a virtual pad that copies a controller ES already knows
            ├─ in games, P1/P2: RetroArch Network RetroPad, UDP 55400/55401 (buttons and analog sticks)
            ├─ in-game actions: RetroArch network commands, UDP 55355
            ├─ cabinet controls: reads/writes /opt/retropie/configs (ES + RetroArch input settings)
            └─ speakers: wpctl (PipeWire), pactl (PulseAudio) or amixer (ALSA)
```

Only Caddy (port 80) and the WebRTC media port (8189) are reachable from the network; everything else listens on
127.0.0.1. The RetroArch UDP ports are firewalled to the Pi itself (`arcade-firewall.service`). Passwords are
stored only as bcrypt hashes in `/etc/arcade-panel/login` (readable by root). Appearance uploads are checked by
their content and kept in `/var/lib/arcade-panel/appearance/`; SVGs are served so that scripts in them cannot run.

Services on the Pi: `caddy`, `mediamtx`, `arcade-control`, `arcade-capture` (started by MediaMTX),
`arcade-firewall`, `wifi-keepalive`.

### Working on the panel

The release ZIP holds only what users need; the tools below are in the repository: `git clone
https://github.com/strajk-/RetroPie-Web.git`. Copy `tools/config.example.psd1` to `local/config.psd1` and fill in the machine's address, SSH user and key. Then see
what would change, and send it (Windows PowerShell):

```powershell
.\tools\deploy.ps1 -DryRun
```

```powershell
.\tools\deploy.ps1
```

On Linux or macOS: `tools/deploy.sh --dry-run`, then `tools/deploy.sh` (same settings file).

Deploy sends only the files that differ, keeps each replaced file's owner and mode, and restarts only what
needs it. It does not restart `arcade-control` while someone has the panel open (that would drop their
controller); add `-Force` (`--force`) to do it anyway. After a change to a page, reload it with Ctrl+F5.

If something was changed directly on the Pi, bring it back here first:

```powershell
.\tools\pull.ps1
```

Both PowerShell scripts take `-Config <file>` to use another settings file, for example for a second machine.

**Making a release:** tag it (`git tag v1.2.3`, then push the tag), build the ZIP (it leaves out the files marked
`export-ignore` in `.gitattributes`) and attach it to a new release of that tag on GitHub:

```powershell
git -c core.autocrlf=false archive --format=zip --prefix=RetroPie-Web-1.2.3/ -o RetroPie-Web-1.2.3.zip v1.2.3
```

**Try the page without a Pi:** serve the folder and open http://127.0.0.1:8099. The controls draw and react,
but there is no stream or connection.

```powershell
python -m http.server 8099 -d pi\opt\arcade-panel\www
```

### Things to keep in mind

- `deploy.ps1` and `deploy.sh` never write to `~/RetroPie` (on some machines that holds the ROMs on another
  drive). Only `install.sh` puts one file there: the menu entry's launcher, `retropiemenu/webpanel.sh`.
- Never open the screen for capture (the vc4 DRM device) while no program owns the display, for example while
  a game starts or quits: the capture would take over the display and EmulationStation would die. The capture
  script and `control.py` wait for an owner for this reason.

## License

RetroPie-Web is free software under the [GNU General Public License v3.0](LICENSE): you may use, change and
share it, and versions you share must stay under the same license. It is not part of RetroPie and not made by
the RetroPie project. The installer downloads Caddy (Apache-2.0) and MediaMTX (MIT) from their official
releases; their code is not in this repository.
