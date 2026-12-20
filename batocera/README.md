# RetroPie-Web on Batocera

The panel also runs on Batocera 44 and later, on a PC and on a Raspberry Pi 3, 4 or 5. The pages, the phone and TV
features and the Android app are the same as on RetroPie. This page covers what is different: installing, the menu
on the TV, and a few things Batocera does its own way.

The live stream on a Raspberry Pi has not been tested on real Pi hardware yet. Everything else was tested on
Batocera's PC version and, without a screen, on its Pi 3 version.

## Contents

- [Install](#install)
- [Updating and removing](#updating-and-removing)
- [On the TV: Ports > Web Panel](#on-the-tv-ports--web-panel)
- [What is different on Batocera](#what-is-different-on-batocera)
- [Cabinet controls on Batocera](#cabinet-controls-on-batocera)
- [The network share](#the-network-share)
- [Files and logs](#files-and-logs)
- [For developers](#for-developers)

## Install

Download the release ZIP and unpack it, as in the main [README](../README.md#1-download). Then pick one way.

### From a computer, over the network

Batocera has SSH on by default. In the unpacked folder:

- Windows: open a terminal there and run `install.cmd -Batocera`.
- Linux or Mac: `bash install.sh --batocera`.

The installer looks for `batocera.local` and signs in as `root`. The password is `linux` unless you turned on
Batocera's security (then EmulationStation shows it under System Settings > Security). If the machine isn't found
by name, add its address: `install.cmd -Batocera -Arcade 192.168.1.23` or
`bash install.sh --batocera --arcade 192.168.1.23`.

It takes a few minutes and needs the internet on the Batocera machine: it downloads Caddy, MediaMTX and a password
module and checks each against its published checksum.

### With the boot drive, without SSH

1. Shut Batocera down and put its boot drive (SD card or USB stick) in the computer.
2. Start the installer as above, without `--batocera`. It finds the drive by its partition called `BATOCERA`. You
   can also name it: `install.cmd -SdCard E:\` or `bash install.sh --sd-card /media/you/BATOCERA`.
3. Put the drive back and start Batocera. It installs the panel in the background once it has started, with a
   notice on the screen, and shows the panel's address when it is done. It needs the internet for that.

If the install fails, it tries again at the next two starts, then gives up and leaves `retropie-web-install.log` on
the drive.

### On the Batocera machine itself

With the unpacked folder on the machine (for example in `/userdata`), run `bash install.sh` there. It says it found
Batocera and asks before it installs.

### Sign in

Open `http://<the machine's address>/` and sign in as `admin` with the password `admin`. You are then asked to
choose your own.

## Updating and removing

Updates work as on RetroPie: Admin Panel > System > *Update now*, or *Choose ZIP*. *Put back* and *Repair* are there
too, and in the TV menu. Batocera's own upgrades keep the panel, its accounts and its settings: everything lives in
`/userdata`.

To remove it, run this on the machine:

```
bash /userdata/system/retropie-web/state/installed/install.sh --uninstall
```

Accounts, appearance and settings stay for a later install; add `--purge` to remove them as well.

## On the TV: Ports > Web Panel

The installer adds *Web Panel* to Batocera's Ports. It shows the panel's address with a QR code to scan with a
phone, and it can:

- add accounts and reset passwords,
- check for updates and install them,
- put back the previous version, or repair the current one.

Move with any controller's d-pad or stick; B chooses and A goes back, as everywhere in Batocera. Names and
passwords are typed on an on-screen keyboard, or on a real one. `--no-menu` at install leaves the entry out.

## What is different on Batocera

| | On Batocera |
|---|---|
| Starting a game | The game starts on top of EmulationStation; the Games page says so. EmulationStation doesn't close and restart around it. |
| Games page | Some games EmulationStation lists can't be started from outside, so they don't show: scripts placed straight in the Ports folder, and a console's own games once it shares a group with another one that has games (the SNES with the Sufami Turbo, for example). Start those on the TV. Ports' own games (like SDLPoP or MrBoom) do show. |
| The web pad in menus | It sends EmulationStation its presses directly, with no extra controller on the TV. B confirms and A goes back, as with Batocera's own controllers. A held direction repeats, faster the longer it's held. |
| The web pad in games | Players 1 and 2 play RetroArch games, as on RetroPie. The extra player does nothing in games. Emulators that are their own programs (N64 on the PC version, some ports) don't take the web pad; the game menu still works there through Batocera's hotkeys. |
| Arcade speakers | The panel's volume is Batocera's own volume and stays after a restart. A mute is lost when Batocera restarts. |
| Command line | `arcade-panel-passwd` without `sudo`: Batocera signs you in as root. |
| Logs | `/userdata/system/logs/retropie-web.log` |

Some lines on the pages still name RetroPie or describe it: the hint under *EmulationStation menus* (A launches
there), *About*, and a few cabinet-controls hints. The pages are shared with RetroPie and were left as they are.

## Cabinet controls on Batocera

The page works the same way as on RetroPie, and its targets mean the same:

- *EmulationStation (menus)* changes the menus. Batocera also builds every game's buttons from these settings, so
  games follow them too, wherever *All platforms* has nothing of its own for that controller type.
- *All platforms (default)* changes the buttons in games only, per controller type: two different controllers can
  have different buttons, and the menus stay as they are. A platform's own setting still wins.
- *Hotkeys in games* is per controller type too. In a game, the hotkeys of player 1's controller apply: Batocera
  gives hotkeys to player 1 only, as RetroArch does on RetroPie.

Batocera keeps no per-controller settings of its own for games, so the panel keeps them, and its game hook puts
them in place for each game as it starts:

| Target on the page | Written to |
|---|---|
| EmulationStation (menus) | `/userdata/system/configs/emulationstation/es_input.cfg` |
| All platforms (default), Hotkeys in games | the panel's own `/userdata/system/configs/retropie-web/controller-types.json`. When a game starts, the game hook `/userdata/system/scripts/retropie_web` writes that game's share of it: each player's buttons into a RetroArch file for that game only (`/userdata/system/configs/retroarch/<platform>/<game>.cfg`, when the game has no such file of its own), and player 1's hotkeys into a Batocera hotkey file (`/userdata/system/configs/evmapy/any.keys`, when there is none). Both go again when the game ends. |
| A platform | `/userdata/system/configs/retroarch/<platform>.cfg`, which Batocera adds to RetroArch's settings for that platform |
| Button combinations | the panel's own `state/combos.json`, used by the same game hook |

Batocera's rules for hotkeys: a hotkey is always Hotkey plus one other button, and that button needs a function
under *EmulationStation (menus)*, because Batocera names it that way. A button has one hotkey: moving one onto a
button replaces what that button did, and the hotkey that was there stays off until you give it a button again. If
you later take a button's function away under *EmulationStation (menus)*, a hotkey you put on that button goes back
to Batocera's own, and the page shows it that way. Fast forward is a toggle on Batocera. The hotkeys you set in
Batocera's own menu are what every controller type starts from.

EmulationStation uses a saved menu change at once; the first save may restart it once. As on RetroPie, nothing can be
saved while a game runs, and *Undo last save* puts the previous files back.

## The network share

Batocera shares its whole disk on the network, by default to anyone and with full rights. The panel hides its own
files there (its code, accounts and keys), from the very start of every boot. The rest of the share stays open. To
close it, turn on Batocera's security: EmulationStation > System Settings > Security > *Enforce security*. Batocera
then asks for a password on the share and for SSH.

While the panel's service is switched off, RetroArch's network control is off too, so nothing listens on its ports.

## Files and logs

Everything is in `/userdata/system/retropie-web`:

| Folder | What |
|---|---|
| `app/` | the panel (the same files as RetroPie's `/opt/arcade-panel`, plus Batocera's own modules) |
| `bin/` | Caddy, MediaMTX and the panel's scripts |
| `etc/` | settings made at install (`env.sh`, the Caddyfile, `mediamtx.yml`) |
| `state/` | accounts, paired devices, appearance, cabinet layout, settings, the copy of the release for *Repair*. Hidden from the network share. |

Outside it: the service `/userdata/system/services/retropie_web`, the game hook `/userdata/system/scripts/retropie_web`,
the Ports entry, a block in `/boot/boot-custom.sh` that hides the panel's files from the share at boot, and
RetroArch's network settings in `batocera.conf`. The uninstall removes all of these. The cabinet page's settings per
controller type (`/userdata/system/configs/retropie-web`) stay, like the accounts in `state/`, unless you add
`--purge`.

`batocera-services status retropie_web` says whether the panel runs; `batocera-services restart retropie_web`
restarts it.

## For developers

`arcade_platform.py` (next to `control.py`) decides at start whether the panel runs on RetroPie or Batocera, and
takes each platform-specific function from `platform_retropie.py` or from `batocera/app/batocera_platform.py`. The
list of those functions and what each returns is in its docstring. `batocera/tools/seam_check.py` checks that both
sides define all of them with the same parameters, and that the shared files still run on RetroPie 4.8's
Python 3.7.

Test VMs, run on Linux with KVM or on Windows in WSL2 (WSLg shows the VM's screen as a window):

| Tool | What |
|---|---|
| `tools/pc-vm.sh` | Batocera's PC version under QEMU: SSH on localhost:2222, the panel on :8070, WebRTC on 8189 |
| `tools/pi-vm.sh` | Batocera's Pi 3 version under QEMU (no screen: for the installer and the backend on ARM) |
| `tools/vm_pads.py` | runs in a VM: arcade encoders and gamepads over uinput, pressed by commands |
| `tools/vm_session.sh` | runs a command signed in to a VM's panel, with a temporary account |
| `tools/es_api_check.py`, `play_check.py`, `accounts_check.py`, `stream_check.mjs` | checks of the API client, playing, accounts and the stream |
| `tools/fake_release.py` | serves a release from a folder, for testing updates |

The tools are left out of release ZIPs.
