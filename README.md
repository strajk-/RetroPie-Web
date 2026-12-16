# Retropie-Web

A web panel for a RetroPie arcade machine on a Raspberry Pi. Open the Pi's address in a browser,
sign in on its login page, and you get:

- **Live view of the screen with sound**, in three modes: low latency (WebRTC), smooth without sound (MJPEG),
  and delayed with sound (HLS, works in every browser). Stream volume is separate from the machine's.
- **A virtual controller** shaped like the console that is running: Game Boy, GBC, GBA, NES, SNES, Mega Drive,
  Master System or Neo Geo, and a navigation pad in the EmulationStation menus. Mouse, touch or keyboard.
- **Your own keyboard and controllers** (anything the browser sees, e.g. an Xbox pad on your PC): under
  *Controls*, switch each device on or off, pick the player it controls, and set its buttons by clicking
  them on a picture of the current console's pad. Saved in your browser; nothing changes on the Pi.
- **Player choice** (P1, P2, or the next free player) for games, per device.
- **Cabinet controls:** draw the arcade's control panel, teach it by pressing the real buttons, then set what
  each button does in EmulationStation, in RetroArch's hotkeys and on every platform, by clicking. Writes
  RetroPie's own config files, with backups and undo. See [docs/cabinet-controls.md](docs/cabinet-controls.md).
- **In-game actions:** back to menu, save/load state, state slot, RetroArch menu, reset.
- **The machine's speakers:** mute and volume.

## Folder layout

| Path | What it is |
|---|---|
| `pi/` | Every file the project installs on the Pi, at its real path: `pi/opt/arcade-panel/control.py` is `/opt/arcade-panel/control.py`. |
| `pi/opt/arcade-panel/www/index.html` | The whole web page (HTML, CSS, JS, controller drawings). |
| `pi/opt/arcade-panel/control.py` | Backend: virtual gamepad, RetroArch control, audio API, MJPEG stream, game detection. |
| `pi/usr/local/bin/arcade-capture-run.sh` | Screen + sound capture (ffmpeg) feeding MediaMTX. |
| `pi/opt/arcade-panel/www/login.html` | The sign-in page, and choosing a new password. |
| `pi/opt/arcade-panel/www/users.html` | Users page (administrators): add and remove accounts, roles, password resets. |
| `pi/opt/arcade-panel/www/appearance.html` | Appearance page (administrators): the panel's name, logo, tab icon and accent colour. |
| `pi/opt/arcade-panel/www/admin.css` | The Admin Panel bar shared by Users, Appearance and Cabinet controls. |
| `pi/opt/arcade-panel/www/appearance.js` | Applies those on every page, the sign-in page included (served at `/auth/appearance.js`). |
| `pi/opt/arcade-panel/www/setup.html` | Cabinet controls: layout editor, teaching, button mapping. |
| `pi/opt/arcade-panel/www/platforms.js`, `platforms.css` | The console pad drawings, shared by both pages. |
| `pi/etc/caddy/Caddyfile` | Web server config: everything except the login page needs a session. |
| `pi/etc/default/arcade-panel.example` | Optional machine settings (pad, audio output, display, user). |
| `tools/deploy.ps1`, `tools/pull.ps1` | Send changes to the Pi / copy the Pi's versions back (Windows PowerShell). |
| `docs/pi-setup.md` | What a Pi needs before the panel works, and recommended fixes. |
| `docs/controller-layouts.md` | How the per-console controllers work and how to add one. |
| `docs/cabinet-controls.md` | How the cabinet controls page works and which files it changes. |
| `config.example.psd1` | Template for the connection settings in `local\config.psd1`. |
| `local/` | Your machine: connection settings and private notes. Ignored by git, never shared. |

## How it fits together

```
Browser ──http :80──> Caddy ─┬─ /login, /auth/*  login page, sign-in   (public)
                             └─ everything else: forward_auth -> control.py /auth/check
                                                 (valid session cookie, or off to /login)
                                  ├─ /            static page  /opt/arcade-panel/www
                                  ├─ /ws, /api/*  control.py   127.0.0.1:8890
                                  ├─ /video/*     MediaMTX WebRTC 127.0.0.1:8889  (media on UDP/TCP 8189)
                                  └─ /hls/*       MediaMTX HLS    127.0.0.1:8888

MediaMTX path "arcade" (started on demand) -> arcade-capture.service -> ffmpeg: kmsgrab screen + PipeWire sound

control.py ─┬─ in the ES menus: a virtual pad that copies the real arcade pad
            ├─ in games, P1/P2: RetroArch Network RetroPad, UDP 55400/55401
            ├─ in-game actions: RetroArch network commands, UDP 55355
            ├─ cabinet controls: reads/writes /opt/retropie/configs (ES + RetroArch input settings)
            └─ speakers: wpctl (PipeWire)
```

Of the panel's parts, only Caddy (port 80) and the WebRTC media port (8189) are reachable from the network;
everything else listens on 127.0.0.1. The RetroArch UDP ports are firewalled to the Pi itself
(`arcade-firewall.service`).

Services on the Pi: `caddy`, `mediamtx`, `arcade-control`, `arcade-capture` (started by MediaMTX),
`arcade-firewall`, `wifi-keepalive`.

## Getting started

1. Prepare the Pi: [docs/pi-setup.md](docs/pi-setup.md).
2. On Windows, copy `config.example.psd1` to `local\config.psd1` and fill in the Pi's address, SSH user and key.
3. From PowerShell in this folder, see what would change, then send it:

```powershell
.\tools\deploy.ps1 -DryRun
```

```powershell
.\tools\deploy.ps1
```

Deploy sends only the files that differ, keeps each replaced file's owner and mode, and restarts only what
needs it. It does not restart `arcade-control` while someone has the panel open (that would drop their
controller); add `-Force` to do it anyway. After a change to `index.html`, reload the page with Ctrl+F5.

If something was changed directly on the Pi, bring it back here first:

```powershell
.\tools\pull.ps1
```

Both scripts take `-Config <file>` to use another settings file, for example for a second machine.

**Try the page without a Pi:** serve the folder and open http://127.0.0.1:8099. The controls draw and react,
but there is no stream or connection.

```powershell
python -m http.server 8099 -d pi\opt\arcade-panel\www
```

**Accounts for the login page.** Each account is an **administrator** or a **regular user**. Regular users can
watch, play and use the in-game buttons. Administrators also get the **Admin Panel** button in the header: Users,
Appearance and Cabinet controls, with one bar to switch between them.
The server checks this on every request, so hiding the menus is not the only protection. Administrators manage
accounts on the Users page: add a user with a password or a one-time password,
change roles, reset passwords, remove users. A one-time password must be replaced at the first sign-in.
Everyone can change their own password from the account menu.

**Appearance.** Administrators set the panel's name, logo, tab icon and accent colour on the Appearance page
(Admin Panel). They show on the sign-in page, in the panel's header and in the browser tab. They are kept in
the panel's state folder (`/var/lib/arcade-panel/appearance/`), not in RetroPie's files. Uploads are checked by
their content (PNG, JPEG, GIF, WebP, SVG, ICO; logo up to 1 MB, icon up to 256 KB), and SVGs are served so that
any script inside them cannot run.

On the Pi the same is possible from the command line. Passwords are stored only as bcrypt hashes, in
`/etc/arcade-panel/login`, readable by root; accounts from before roles existed count as administrators.
Changing a password signs that account out everywhere.

```
sudo arcade-panel-passwd USERNAME [--admin|--user]   # add an account, or change its password
sudo arcade-panel-passwd --role USERNAME admin|user  # change the role
sudo arcade-panel-passwd --list                      # or --delete USERNAME
```

Sessions last until the browser closes, or 30 days with "Keep me signed in". Five wrong passwords in ten
minutes lock signing in from that address for a minute.

## When something goes wrong

- **Stream frozen or black:** switch the mode at the top, or reload the page. The capture restarts itself
  when it stops getting frames; `journalctl -u arcade-capture -n 30` shows why.
- **Controller does nothing:** the title of the controller card says whether it is connected.
  `curl 127.0.0.1:8890/status` on the Pi shows the backend's view (clients, game, system).
- **EmulationStation gone, black screen:** `sudo systemctl restart getty@tty1` brings it back (autostart).
- **Logs:** `journalctl -u arcade-control`, `-u mediamtx`, `-u caddy`.

## Things to keep in mind

- `deploy.ps1` never writes to `~/RetroPie` (on many machines that holds the ROMs, sometimes on another drive).
- Never open the screen for capture (the vc4 DRM device) while no program owns the display, for example while
  a game starts or quits: the capture would take over the display and EmulationStation would die. The capture
  script and `control.py` wait for an owner for this reason.
- Mute the speakers before starting a game just to test something.
