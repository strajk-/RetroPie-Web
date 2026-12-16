# Setting up a Pi for the panel

What a RetroPie machine needs before the files in `pi/` work.

**Tested with:** Raspberry Pi 4B, Debian 13 (Trixie) with a 32-bit (armhf) userland and the 64-bit
Raspberry Pi kernel 6.18, RetroPie with RetroArch 1.19, MediaMTX 1.22, Caddy 2.6, ffmpeg 7.1, PipeWire 1.4.
Other models and versions may work but are untested.

## Required

1. **KMS display driver.** The stream grabs the screen with ffmpeg's `kmsgrab`, which needs full KMS.
   In `/boot/firmware/config.txt`, under `[pi4]`: `dtoverlay=vc4-kms-v3d` (not `vc4-fkms-v3d`). Reboot.

2. **Packages:**
   ```
   sudo apt install caddy ffmpeg python3-aiohttp python3-evdev python3-bcrypt pipewire pipewire-pulse wireplumber iptables
   ```
   **MediaMTX** is not packaged: download a release from github.com/bluenviron/mediamtx (`linux_armv7` for an
   armhf userland, `linux_arm64` for a 64-bit one) and put the `mediamtx` binary in `/opt/mediamtx/`.

3. **Install the files.** Everything under `pi/` goes to the same path on the Pi. From Windows,
   `.\tools\deploy.ps1` does that (set up `local\config.psd1` first, see the README). Then on the Pi:
   ```
   sudo systemctl daemon-reload
   sudo systemctl enable --now mediamtx arcade-control arcade-firewall wifi-keepalive
   ```
   The files under `pi/home/pi/` belong in the home folder of the user that runs EmulationStation.

4. **Login.** `pi/etc/caddy/Caddyfile` comes with the other files; restart Caddy after installing it
   (`sudo systemctl restart caddy`). Then create the first account for the login page, an administrator (it
   asks for the password and stores only its bcrypt hash, in `/etc/arcade-panel/login`). Further accounts can
   be added from the panel's Users page.
   ```
   sudo arcade-panel-passwd USERNAME --admin
   ```

5. **RetroArch network control**, for the in-game buttons and players 1/2. In
   `/opt/retropie/configs/all/retroarch.cfg`:
   ```
   network_cmd_enable = "true"
   network_remote_enable = "true"
   network_remote_enable_user_p1 = "true"
   network_remote_enable_user_p2 = "true"
   ```
   Some system configs (`/opt/retropie/configs/<system>/retroarch.cfg`) carry a full copy of every setting
   and override `all`. Find them with `grep -l network_cmd_enable /opt/retropie/configs/*/retroarch.cfg`
   and set the same four lines there.
   These ports accept unauthenticated UDP; `arcade-firewall.service` drops them unless they come from the Pi.

6. **The user.** The capture hook runs as the MediaMTX user (`pi` in `mediamtx.service`) and starts the
   capture with `sudo -n systemctl start arcade-capture.service`, so that user needs passwordless sudo
   (RetroPie's default `pi` user has it).

## Machine settings

The defaults suit a Pi 4 with the "Zero Delay" DragonRise USB arcade encoder, sound on the headphone jack and
user `pi`. If yours differs, copy `/etc/default/arcade-panel.example` to `/etc/default/arcade-panel` and set
what differs: the user, the display device, the audio output, the stream frame rate, and the identity and
buttons of your arcade pad (the web controller copies it so EmulationStation reuses its mapping).
Then `sudo systemctl restart arcade-control`.

## Recommended

- **Reach the Pi over IPv4 only via Avahi** if you open the panel by its `.local` name. When that name resolved
  to an IPv6 link-local address, Firefox's WebRTC gathered only an unusable `fe80::` candidate and the
  low-latency stream never started. In `/etc/avahi/avahi-daemon.conf`: `use-ipv6=no` and
  `publish-aaaa-on-ipv4=no`, then `sudo systemctl restart avahi-daemon`.
- **On Wi-Fi, turn power saving off**, or the chip dozes between packets and adds up to ~100 ms to every
  button press and video frame: `sudo nmcli connection modify <connection> 802-11-wireless.powersave 2`.
  `wifi-keepalive.service` (included) keeps it awake as well.
- **Headphone-jack audio:** `pi/home/pi/.config/wireplumber/wireplumber.conf.d/51-analog-softmixer.conf` keeps
  the Pi 4 jack's hardware mixer at 0 dB and does the volume in software, so 100% never clips.
- **EmulationStation video previews crash on Debian 13** because of VLC's TagLib plugin (it overruns a buffer on
  MP4s with cover art). Switch the plugin off; the diversion survives VLC updates:
  ```
  P=/usr/lib/arm-linux-gnueabihf/vlc/plugins/meta_engine/libtaglib_plugin.so
  sudo dpkg-divert --add --rename --divert $P.disabled $P
  sudo /usr/lib/arm-linux-gnueabihf/vlc/vlc-cache-gen -f /usr/lib/arm-linux-gnueabihf/vlc/plugins
  ```
