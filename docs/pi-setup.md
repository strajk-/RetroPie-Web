# Setting up a machine for the panel

The installer does everything on this page. From Windows, `install.cmd` sends the panel to the arcade over SSH,
or puts it on its SD card; from Linux and macOS, `install.sh` does the same. Either way, `install.sh` then runs
on the arcade (see the README). On the arcade itself, run `sudo ./install.sh`.

You don't need this page to install the panel. It explains what the installer sets up, for checking it, doing it
by hand, or finding out why something differs on your machine.

---

## Installing from the SD card

For people who would rather not switch on SSH, the same installers put the panel on the arcade's SD card
instead, when the card is in the PC. They copy it to a folder `arcade-panel` on the card's boot partition, the
part Windows and macOS can read. Then they add a one-time command to the end of that partition's `cmdline.txt`,
the way Raspberry Pi Imager applies its first-start settings. `tools/sd-card.sh` does the rest on the arcade, over
two starts.

### The next start

Before the usual start-up (`systemd.run=`), it first takes that command out of `cmdline.txt` again, so the
arcade can never get stuck starting it. It then copies the panel to `/var/lib/arcade-panel/card-install`, adds a
service for the next step, removes the folder from the card and restarts the arcade. Nothing else changes in
this step.

### The start after that

Once the network is up and before EmulationStation, the service `arcade-panel-card-install` runs
`install.sh --here --yes`, with the answer about sound given on the PC, and shows its progress on the screen.

- When it succeeds, it removes itself and shows the panel's address with a QR code. It restarts the arcade if it
  switched the display driver ([step 7](#7-full-kms-display-driver-pi-4--400)); otherwise EmulationStation
  starts as usual.
- When it fails (no internet, for example), it leaves its log on the card (`arcade-panel-install.log`), lets
  EmulationStation start, and tries again at the next start, three times in all.

### Cancelling

The copy of `cmdline.txt` from before is kept on the card as `arcade-panel/cmdline.txt.before` until the arcade
starts. To cancel before that, delete the `arcade-panel` folder from the card; the command then removes itself at
the next start.

---

## Tested with

Other models and versions may well work; they are untested.

### Raspberry Pi 4B, Debian 13 (Trixie)

A 32-bit (armhf) userland, 64-bit Raspberry Pi kernel 6.18, RetroPie with RetroArch 1.19, MediaMTX 1.22, Caddy
2.6, ffmpeg 7.1 and PipeWire 1.4. The whole panel was tested here, on real hardware.

### The official RetroPie 4.8 image for the Pi 4

Raspbian 10 Buster, Python 3.7, ffmpeg 4.1. Tested in a container made from the image: the installer, sign-in,
roles, appearance, the cabinet controls' data, the stream's encoder settings and the RetroPie menu entry. Screen
capture, sound and the encoders need the real hardware and were not part of that test.

In the same kind of container running systemd, with test releases from a local stand-in for GitHub:

- updates from the System page, downloaded by the arcade, and a ZIP sent from the browser while the arcade could
  not reach the release;
- updates from the RetroPie menu;
- restarting EmulationStation, and restarting and shutting down from the System page.

### The SD card route, in QEMU

That image, freshly written and started in an emulated Raspberry Pi 2 (QEMU): RetroPie's own first start, both
steps above, then an ordinary start with the panel running. `cmdline.txt` ended as before. Not covered: a real
Pi's firmware reading `cmdline.txt`.

### Raspberry Pi OS Lite, Debian 13 (Trixie), 2026-12-15

32-bit, with RetroPie's folders and config files and a user that is not `pi`: the installer and the panel, in a
container made from the image.

---

## What install.sh does

### 1. Package sources (Raspbian 10 only)

Raspbian Buster moved to `legacy.raspbian.org`. The old address no longer answers, so nothing can be installed
until `/etc/apt/sources.list` points there. The old file is kept as `sources.list.before-arcade-panel`.

### 2. Packages

```
ffmpeg python3 python3-aiohttp python3-evdev python3-bcrypt python3-pil iptables curl ca-certificates dialog qrencode
```

- Caddy: the `caddy` package where the system has one (Debian 12 and later; Raspbian's 32-bit archive has none),
  else the official release (checksum checked) with its own service.
- MediaMTX is not packaged anywhere: the official release (`linux_armv7` for an armhf userland, `linux_arm64`
  for a 64-bit one), checksum checked, in `/opt/mediamtx/`.

### 3. Sound in the stream

The stream's sound needs a sound server. With PipeWire (`pipewire-pulse`) or PulseAudio it just works.

RetroPie's own images run plain ALSA and leave PulseAudio out on purpose, because it costs some performance. The
installer asks whether to add it (default: no). Without a sound server, the stream has no sound; the
speakers' mute and volume in the panel still work, through `amixer`.

### 4. The files

The files under `pi/` go to the same paths. The files under `pi/home/pi/` belong in the home folder of the user
that runs EmulationStation. The PipeWire headphone-jack setting goes there only where WirePlumber is installed,
and `pad.py` is a developer's test tool that is not installed.

A sudo rule (`/etc/sudoers.d/arcade-panel`) lets that user start and stop the screen capture (MediaMTX's stream
hook) and run the menu entry. When that user is not `pi`, a drop-in sets it for `mediamtx.service`.

### 5. RetroArch network control

For the in-game buttons and players 1 and 2, the installer sets these in
`/opt/retropie/configs/all/retroarch.cfg`:

```
network_cmd_enable = "true"
network_remote_enable = "true"
network_remote_enable_user_p1 = "true"
network_remote_enable_user_p2 = "true"
```

Some system configs (`/opt/retropie/configs/<system>/retroarch.cfg`) carry a full copy of every setting and
override `all`. The installer sets the same lines in those, and each changed file keeps a `.before-arcade-panel`
copy.

These ports accept unauthenticated UDP, so `arcade-firewall.service` drops them unless they come from the machine
itself.

### 6. The web controller in EmulationStation

The web controller copies a controller EmulationStation already has a config for (same name and ids), so the
menus understand it.

If ES knows no joystick at all, the installer adds a config for the controller's own name, "Arcade Panel Pad"
(`control.py --add-es-config`). ES finds configs by name too and reads the file whenever a controller appears,
so no restart is needed.

### 7. Full KMS display driver (Pi 4 / 400)

The stream grabs the screen with ffmpeg's `kmsgrab`, tested with the full KMS driver. If `config.txt` has
`dtoverlay=vc4-fkms-v3d` (RetroPie 4.8's default), the installer offers to change it to `vc4-kms-v3d`. The
change takes effect after a reboot, and the old file is kept.

### 8. The first account

The first account is `admin` with the password `admin`, which must be changed at the first sign-in. The
installer makes it with `arcade-panel-passwd --default-admin`, only when there are no accounts yet.

### 9. "Web Panel" in the RetroPie menu

The installer adds `~/RetroPie/retropiemenu/webpanel.sh`, one line that starts
`/opt/arcade-panel/menu/arcade-panel-menu`, and the entry's name, description and icon in the RetroPie menu's
gamelist. The entry shows after EmulationStation restarts.

Text is typed with RetroPie's on-screen keyboard where it has one (`/opt/retropie/admin/joy2key/osk.py`), else
with the menu's own.

### 10. Services

`caddy`, `mediamtx`, `arcade-control` and `arcade-firewall` are enabled and started, and so is
`arcade-panel-recover`, which runs at start-up only after a cut-off update. `wifi-keepalive` is added too when the
machine is on Wi-Fi.

MediaMTX offers browsers the addresses the Pi had when it started. So `arcade-control` restarts it
(`systemctl try-restart mediamtx`) when a new IPv4 address appears and stays for about 10 seconds, for example
after switching from Wi-Fi to a cable, and once shortly after boot.

---

## Updates, games and power

What the panel itself does on the arcade, after the install.

### Updates

Updates start from Admin Panel > System or from the RetroPie menu's *Web Panel* entry.

`update.py` asks GitHub for the latest release and downloads its ZIP, or takes the one the browser sends (up to
64 MB). It checks the ZIP's SHA-256 against the one GitHub lists; for a ZIP from the browser, when the browser
could reach GitHub. It then unpacks the ZIP in `/var/lib/arcade-panel/update/`.

It runs the release's `install.sh --here --yes` as a unit of its own (`arcade-panel-update`, through
`systemd-run`), so the install carries on while it restarts `arcade-control`. The menu entry starts the same
unit, so each side sees an update the other started. The output goes to `/var/lib/arcade-panel/update.log`.

With `ARCADE_PANEL_PROGRESS` set to a file, `install.sh` writes its progress there: percent and step, and apt's
own progress during package installs. The System page and the menu show it as a progress bar.

An update is refused while a game or another update runs. While an update runs, the panel refuses restarting or
shutting down the arcade, restarting EmulationStation, starting games and saving the cabinet's buttons.

The installed version is in `/opt/arcade-panel/VERSION`. A copy straight from git, not from a release, shows as
"Development version". To test updates without publishing a release, set `ARCADE_RELEASES_URL` in
`/etc/default/arcade-panel` to an address that answers like GitHub's `releases/latest`.

### When an update goes wrong

Before it replaces anything, `install.sh` saves the panel as it is in `/var/lib/arcade-panel/rollback/`: its
files, service settings and the kept copy of the installed release, with a script that puts them back. Each file
is then written next to its place and renamed over it, so a power cut leaves the old file or the new one, never
half of one.

- If the install fails after that point, or the panel does not answer within 90 seconds of its restart, the
  snapshot is put back at once.
- If the update is cut off (power, a restart), `arcade-panel-recover.service` puts it back at the next start,
  before the panel starts. It also finishes a package install that was cut off: `dpkg --configure -a`, then
  `apt-get -f install` from the packages already downloaded.

RetroPie's own settings that an update changes are not undone, and packages are not removed.

The snapshot stays after a good update. *Put back* returns to the version before it, from Admin Panel > System,
the RetroPie menu, or this command:

```
sudo arcade-panel-recover --previous
```

*Repair* installs the current version again from the copy kept in `/var/lib/arcade-panel/installed/`.

### Starting a game

EmulationStation 2.12 has no way to be told to start a game, so the panel does it from outside.

It reads the systems from `es_systems.cfg` (`~/.emulationstation/` first, else `/etc/emulationstation/`) and the
games from the ROM folders and their `gamelist.xml`, leaving out entries marked `hidden`. It never writes there.

To start a game, the panel:

1. closes EmulationStation (SIGTERM, as its own Quit does);
2. waits for the console it was started from (tty1) to be free;
3. types `bash /opt/arcade-panel/play.sh '<the system's command>'` there, with the game in place of `%ROM%`.

`play.sh` runs the game, then EmulationStation again.

Typing into a console uses TIOCSTI. Where the kernel has `dev.tty.legacy_tiocsti = 0`, only root may do that,
and `arcade-control` runs as root.

### Switching games

To switch games while one runs, the panel sends RetroArch's QUIT.

- If the running game came from `play.sh`, the panel first writes the new command to
  `/tmp/arcade-panel-next-game`. `play.sh` starts it as soon as the old one ends, without EmulationStation in
  between. A file older than a minute is ignored.
- A game started from EmulationStation returns to EmulationStation, which is then closed as above.

### What the pages show meanwhile

While it starts, switches or quits a game, the panel tells every page what it is doing (the `busy` field of its
state messages), and the pages cover the stream with it.

A step ends when the expected program owns the screen, read from the DRM master in
`/sys/kernel/debug/dri/*/clients`. The display device itself is never opened; without debugfs the panel goes by
the processes instead.

The capture then restarts, in about 2 seconds on a Pi 4. It starts again as soon as its ffmpeg ends, once the new
program has owned the screen for 0.6 s, with that program's pixel format remembered from its first probe
(`/run/arcade-capture.formats`; a remembered format that fails is probed again).

The pages cover that time themselves until new frames arrive, and reconnect as soon as the stream has stopped
for 2 s. The arcade holds the request until the stream is back.

### Game lists and box art

Reading a game list and making a thumbnail of its box art are slow on a Pi, so helper processes do it
(`library.py worker`), never the panel itself, whose event loop also carries the controllers' input.

The game lists are kept in `/var/lib/arcade-panel/library/` until a ROM folder or its `gamelist.xml` changes. Box
art is shown as 240-pixel-wide JPEGs made with Pillow (ffmpeg where Pillow cannot), kept in
`/var/lib/arcade-panel/thumbs/`.

Thirty seconds after the panel starts, and every six hours, `library.py warm` prepares all of it ahead of time,
at the lowest CPU and disk priority, and stops while a game runs. It also removes thumbnails no box art needs any
more, and measures each system's usual box shape: the median width / height of its thumbnails, in
`library/art-shapes.json`. The page gives every card of that system that shape.

On a Pi 4 it makes about 35 thumbnails a second, 4900 in under three minutes.

### Power

Restarting EmulationStation, and restarting and shutting down the arcade (Admin Panel > System), go through
EmulationStation's own markers (`/tmp/es-restart`, `/tmp/es-sysrestart`, `/tmp/es-shutdown`, then SIGTERM), so
it saves its settings first. If the arcade is still up 25 seconds later, `systemctl reboot` or `poweroff`
follows.

During a game, or without EmulationStation, restart and shut down use `systemctl` straight away. Restarting
EmulationStation is refused during a game.

---

## Machine settings

Without settings, the panel finds:

- the RetroPie user: the owner of `/opt/retropie/configs/all`;
- the display: the card with a screen connected, the Pi's vc4 first;
- the audio output: the default one;
- the controller to copy.

To change one, copy `/etc/default/arcade-panel.example` to `/etc/default/arcade-panel` and set it there. Then
restart the panel:

```
sudo systemctl restart arcade-control
```

---

## Recommended

### Reach the Pi over IPv4 only via Avahi

Do this if you open the panel by its `.local` name. When that name resolved to an IPv6 link-local address,
Firefox's WebRTC gathered only an unusable `fe80::` candidate and the low-latency stream never started.

In `/etc/avahi/avahi-daemon.conf`, set:

```
use-ipv6=no
publish-aaaa-on-ipv4=no
```

Then restart the service:

```
sudo systemctl restart avahi-daemon
```

### On Wi-Fi, turn power saving off

Otherwise the chip dozes between packets and adds up to ~100 ms to every button press and video frame:

```
sudo nmcli connection modify <connection> 802-11-wireless.powersave 2
```

`wifi-keepalive.service` keeps it awake as well.

### Headphone-jack audio with PipeWire

`pi/home/pi/.config/wireplumber/wireplumber.conf.d/51-analog-softmixer.conf` keeps the Pi 4 jack's hardware
mixer at 0 dB and does the volume in software, so 100% never clips.

### EmulationStation video previews crash on Debian 13

VLC's TagLib plugin overruns a buffer on MP4s with cover art. Switch the plugin off; the diversion survives VLC
updates:

```
P=/usr/lib/arm-linux-gnueabihf/vlc/plugins/meta_engine/libtaglib_plugin.so
sudo dpkg-divert --add --rename --divert $P.disabled $P
sudo /usr/lib/arm-linux-gnueabihf/vlc/vlc-cache-gen -f /usr/lib/arm-linux-gnueabihf/vlc/plugins
```
