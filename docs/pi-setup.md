# Setting up a machine for the panel

The installer does everything on this page: `install.cmd` from Windows or `install.sh` from Linux and macOS
send the panel to the arcade over SSH, or put it on its SD card, and run `install.sh` there (see the README); on
the arcade itself it is `sudo ./install.sh`. You do not need this page to install the panel. It explains what the
installer sets up, for checking it, doing it by hand, or finding out why something differs on your machine.

## Installing from the SD card

For people who would rather not switch on SSH, the same installers put the panel on the arcade's SD card
instead, when the card is in the PC. They copy it to a folder `arcade-panel` on the card's boot partition (the
part Windows and macOS can read) and add a one-time command to the end of that partition's `cmdline.txt`, the
way Raspberry Pi Imager applies its first-start settings. `tools/sd-card.sh` does the rest on the arcade:

1. **At the next start**, before the usual start-up (`systemd.run=`), it takes that command out of `cmdline.txt`
   again (first of all, so the arcade can never get stuck starting it), copies the panel to
   `/var/lib/arcade-panel/card-install`, adds a service for the next step, removes the folder from the card and
   restarts the arcade. Nothing else changes in this step.
2. **At the start after that**, once the network is up and before EmulationStation, the service
   `arcade-panel-card-install` runs `install.sh --here --yes` (with the answer about sound given on the PC),
   showing its progress on the screen. When it succeeds it removes itself, shows the panel's address with a QR
   code, and restarts the arcade if it switched the display driver (step 7 below); EmulationStation starts as
   usual otherwise. When it fails (no internet, for example) it leaves its log on the card
   (`arcade-panel-install.log`), lets EmulationStation start, and tries again at the next start, three times
   in all.

The copy of `cmdline.txt` from before is kept on the card as `arcade-panel/cmdline.txt.before` until the
arcade starts. To cancel before that, delete the `arcade-panel` folder from the card; the command then removes
itself at the next start.

## Tested with

- **Raspberry Pi 4B, Debian 13 (Trixie)**, 32-bit (armhf) userland, 64-bit Raspberry Pi kernel 6.18, RetroPie with
  RetroArch 1.19, MediaMTX 1.22, Caddy 2.6, ffmpeg 7.1, PipeWire 1.4: the whole panel, on real hardware.
- **The official RetroPie 4.8 image for the Pi 4** (Raspbian 10 Buster, Python 3.7, ffmpeg 4.1): the installer,
  sign-in, roles, appearance, the cabinet controls' data, the stream's encoder settings and the RetroPie menu
  entry, in a container made from the image. Screen capture, sound and the encoders need the real hardware and
  were not part of that test.
- **Installing from the SD card**, with that image freshly written and started in an emulated Raspberry Pi 2
  (QEMU): RetroPie's own first start, both steps above, then an ordinary start with the panel running;
  `cmdline.txt` ended as before. Not covered: a real Pi's firmware reading `cmdline.txt`.
- **Raspberry Pi OS Lite, Debian 13 (Trixie), 2026-12-15**, 32-bit, with RetroPie's folders and config files and
  a user that is not `pi`: the installer and the panel, in a container made from the image.

Other models and versions may well work; they are untested.

## What install.sh does

1. **Package sources (Raspbian 10 only).** Raspbian Buster moved to `legacy.raspbian.org`; the old address no
   longer answers, so nothing can be installed until `/etc/apt/sources.list` points there (the old file is kept
   as `sources.list.before-arcade-panel`).

2. **Packages:** `ffmpeg python3 python3-aiohttp python3-evdev python3-bcrypt iptables curl ca-certificates dialog
   qrencode`, and Caddy: the `caddy` package where the system has one (Debian 12 and later; Raspbian's 32-bit
   archive has none), else the official release (checksum checked) with its own service. **MediaMTX** is not packaged anywhere: the official release
   (`linux_armv7` for an armhf userland, `linux_arm64` for a 64-bit one), checksum checked, in `/opt/mediamtx/`.

3. **Sound in the stream** needs a sound server. With PipeWire (`pipewire-pulse`) or PulseAudio it just works.
   RetroPie's own images run plain ALSA and leave PulseAudio out on purpose, because it costs some performance:
   the installer asks whether to add it (default: no). Without one, the stream shows the picture only; the
   speakers' mute and volume in the panel still work (through `amixer`).

4. **The files** under `pi/` go to the same paths. The files under `pi/home/pi/` belong in the home folder of
   the user that runs EmulationStation (the PipeWire headphone-jack setting only where WirePlumber is installed;
   `pad.py` is a developer's test tool and is not installed). A sudo rule (`/etc/sudoers.d/arcade-panel`) lets
   that user start and stop the screen capture (MediaMTX's stream hook) and run the menu entry. When that user is
   not `pi`, a drop-in sets it for `mediamtx.service`.

5. **RetroArch network control**, for the in-game buttons and players 1/2. In
   `/opt/retropie/configs/all/retroarch.cfg`:
   ```
   network_cmd_enable = "true"
   network_remote_enable = "true"
   network_remote_enable_user_p1 = "true"
   network_remote_enable_user_p2 = "true"
   ```
   Some system configs (`/opt/retropie/configs/<system>/retroarch.cfg`) carry a full copy of every setting and
   override `all`; the installer sets the same lines in those (each changed file keeps a
   `.before-arcade-panel` copy). These ports accept unauthenticated UDP; `arcade-firewall.service` drops them
   unless they come from the machine itself.

6. **The web controller in EmulationStation.** It copies a controller EmulationStation already has a config for
   (same name and ids), so the menus understand it. If ES knows no joystick at all, the installer adds a config
   for the controller's own name, "Arcade Panel Pad" (`control.py --add-es-config`); ES finds configs by name too
   and reads the file whenever a controller appears, so no restart is needed.

7. **Full KMS display driver (Pi 4 / 400).** The stream grabs the screen with ffmpeg's `kmsgrab`, tested with
   the full KMS driver. If `config.txt` has `dtoverlay=vc4-fkms-v3d` (RetroPie 4.8's default), the installer
   offers to change it to `vc4-kms-v3d` (after a reboot; the old file is kept).

8. **The first account:** `admin` with the password `admin`, which must be changed at the first sign-in
   (`arcade-panel-passwd --default-admin`; only when there are no accounts yet).

9. **"Web Panel" in the RetroPie menu:** `~/RetroPie/retropiemenu/webpanel.sh` (one line: it starts
   `/opt/arcade-panel/menu/arcade-panel-menu`) and its name, description and icon in the RetroPie menu's
   gamelist. It shows after EmulationStation restarts. Text is typed with RetroPie's on-screen keyboard where
   it has one (`/opt/retropie/admin/joy2key/osk.py`), else with the menu's own.

10. **Services:** `caddy`, `mediamtx`, `arcade-control`, `arcade-firewall` enabled and started;
    `wifi-keepalive` too when the machine is on Wi-Fi. MediaMTX offers browsers the addresses the Pi had when
    it started, so `arcade-control` restarts it (`systemctl try-restart mediamtx`) when a new IPv4 address
    appears and stays for about 10 seconds, for example after switching from Wi-Fi to a cable, and once shortly
    after boot.

## Machine settings

Without settings the panel finds the RetroPie user (the owner of `/opt/retropie/configs/all`), the display (the
card with a screen connected, the Pi's vc4 first), the audio output (the default one) and the controller to copy.
To change one, copy `/etc/default/arcade-panel.example` to `/etc/default/arcade-panel` and set it there; then
`sudo systemctl restart arcade-control`.

## Recommended

- **Reach the Pi over IPv4 only via Avahi** if you open the panel by its `.local` name. When that name resolved
  to an IPv6 link-local address, Firefox's WebRTC gathered only an unusable `fe80::` candidate and the
  low-latency stream never started. In `/etc/avahi/avahi-daemon.conf`: `use-ipv6=no` and
  `publish-aaaa-on-ipv4=no`, then `sudo systemctl restart avahi-daemon`.
- **On Wi-Fi, turn power saving off**, or the chip dozes between packets and adds up to ~100 ms to every
  button press and video frame: `sudo nmcli connection modify <connection> 802-11-wireless.powersave 2`.
  `wifi-keepalive.service` keeps it awake as well.
- **Headphone-jack audio with PipeWire:** `pi/home/pi/.config/wireplumber/wireplumber.conf.d/51-analog-softmixer.conf`
  keeps the Pi 4 jack's hardware mixer at 0 dB and does the volume in software, so 100% never clips.
- **EmulationStation video previews crash on Debian 13** because of VLC's TagLib plugin (it overruns a buffer on
  MP4s with cover art). Switch the plugin off; the diversion survives VLC updates:
  ```
  P=/usr/lib/arm-linux-gnueabihf/vlc/plugins/meta_engine/libtaglib_plugin.so
  sudo dpkg-divert --add --rename --divert $P.disabled $P
  sudo /usr/lib/arm-linux-gnueabihf/vlc/vlc-cache-gen -f /usr/lib/arm-linux-gnueabihf/vlc/plugins
  ```
