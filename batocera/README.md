# RetroPie-Web on Batocera (experimental)

<p align="center">
  <img src="https://raw.githubusercontent.com/strajk-/RetroPie-Web/main/docs/screenshots/batocera.png" alt="The panel in a browser, with Batocera's EmulationStation live on the Super Nintendo in its console carousel, and the controller card showing the menu buttons" width="100%">
</p>

Batocera support is experimental. The panel runs on Batocera 44 and later, on a PC and on a Raspberry Pi 3, 4 or 5,
with the same pages, phone features and Android app as on RetroPie. This page covers what is different.

## Contents

- [Install](#install)
- [Updating and removing](#updating-and-removing)
- [The Web Panel menu in Ports](#the-web-panel-menu-in-ports)
- [What is different on Batocera](#what-is-different-on-batocera)
- [Cabinet controls on Batocera](#cabinet-controls-on-batocera)
- [The network share](#the-network-share)
- [Files and logs](#files-and-logs)
- [For developers](#for-developers)

## Install

Download the release ZIP and unpack it, as in the main [README](../README.md#1-download). Then pick one of three
ways.

### From a computer, over the network

Batocera has SSH on by default. Start the installer from the unpacked folder:

- Windows: double-click `install.cmd`.
- Linux or Mac: open a terminal in the folder and type `bash install.sh`.

It asks which system your arcade runs: type `2` for Batocera. It then looks for `batocera.local` and signs in as
`root`, with the password `linux`. If you turned on Batocera's security, EmulationStation shows the password under
System Settings > Security.

If you pick the wrong system, the installer notices when it signs in and stops before changing anything. To skip
the question, add `-Batocera` (Windows) or `--batocera` (Linux or Mac).

If the machine isn't found by name, give its address: `install.cmd -Batocera -Arcade 192.168.1.23` or
`bash install.sh --batocera --arcade 192.168.1.23`.

The install takes a few minutes. The Batocera machine needs the internet for it: it downloads Caddy, MediaMTX and a
password module, and checks each one against its published checksum.

### With the boot drive, without SSH

1. Shut Batocera down and put its boot drive (SD card or USB stick) in the computer.
2. Start the installer as above. It finds the drive by its partition called `BATOCERA` and offers to put the panel
   on it. You can also name the drive: `install.cmd -SdCard E:\` or `bash install.sh --sd-card /media/you/BATOCERA`.
3. Put the drive back and start Batocera. It installs the panel once it has started, and needs the internet for
   that.

What the screen shows, once EmulationStation's menu is up:

- **While it installs:** a full-screen progress screen, as on RetroPie. It shows the current step with a progress
  bar, how long the step and the whole install have taken, and the installer's last messages.
- **Without internet:** a line saying so, and how much longer it waits (5 minutes at most).
- **When it's done:** the panel's address, a QR code to scan with a phone, and how to sign in.
- **If it failed:** what went wrong, whether it tries again at the next start, and where its log is.

The result screen closes with any button, or by itself after 90 seconds (60 after a failure). If nobody pressed a
button, EmulationStation also shows the result in a message box.

If something gets in the way:

- **Hotkey + Start** closes the progress screen, to set up Wi-Fi for example. The install goes on, a notice shows
  the current step every 10 seconds, and the result screen comes back at the end.
- **A game is running:** the screen waits until the game ends.
- **The screen doesn't appear within a minute, or doesn't close:** EmulationStation ends it, and the notices and the
  message box take over. They also do on a machine where the screen can't be drawn at all.
- **The install fails:** it tries again at the next two starts. The third try says it is the last one. After that
  it gives up and leaves `retropie-web-install.log` on the drive.

While the install runs, the progress screen is a hidden game in Batocera's Pygame system, and it removes itself
afterwards. If the arcade is switched off before that, the next install, update or repair of the panel removes it.

### On the Batocera machine itself

With the unpacked folder on the machine (in `/userdata`, for example), run `bash install.sh` there. It says it
found Batocera and asks before it installs.

### Sign in

Open `http://<the machine's address>/` and sign in as `admin` with the password `admin`. The panel then asks you to
choose your own password.

## Updating and removing

Updates work as on RetroPie: Admin Panel > System > *Update now*, or *Choose ZIP*. *Put back* and *Repair* are
there too, and in the Web Panel menu in Ports. Batocera's own upgrades keep the panel, its accounts and its
settings, because everything lives in `/userdata`.

To remove the panel, run this on the machine:

```
bash /userdata/system/retropie-web/state/installed/install.sh --uninstall
```

Accounts, appearance and settings stay for a later install. Add `--purge` to remove them too.

## The Web Panel menu in Ports

The installer adds *Web Panel* to Batocera's Ports. It shows the panel's address with a QR code to scan with a
phone, and it can:

- add accounts and reset passwords
- check for updates and install them
- put back the previous version, or repair the current one

Buttons:

- Move with any controller's d-pad or stick.
- **B chooses and A goes back**, as everywhere in Batocera's menus. These are Batocera's names: on a pad with A
  printed on its bottom button, that bottom button chooses. If *Switch confirm & cancel buttons* is on in
  EmulationStation, the menu keeps these buttons and its top line says so.
- **Hotkey + Start** closes the menu, as it closes a game.
- Names and passwords are typed on an on-screen keyboard, or on a real keyboard.

A controller plugged in while the menu is open works in it within half a second.

Batocera's Raspberry Pi 3 version has no terminal program, so there the menu draws its own. It looks and works the
same. To install without the menu, add `--no-menu`.

## What is different on Batocera

### Games

- **Starting a game:** the game starts on top of EmulationStation, which doesn't close and restart around it. The
  Games page says so before it starts a game.
- **Games EmulationStation can't start for the panel:** scripts placed straight in the Ports folder, and a console's
  own games once it shares a menu entry with another console that has games (the SNES once the Sufami Turbo has
  some, for example). They are still on the Games page. For those, EmulationStation closes while the game runs and
  opens again when you quit, as on RetroPie for games started from the panel.
- **What those games miss:** going back takes longer, a few seconds or more with a large collection, because
  EmulationStation reads its game lists again. They start without the save state EmulationStation would pick,
  without its light gun, wheel, trackball and spinner settings, without netplay, and without its question about a
  missing BIOS. Their play counts are kept as usual.
- **Restart or Shut down during a game** (System page): the game is closed the clean way first, so the emulator
  saves, as Batocera does for its own games. This takes up to about 15 seconds longer.

### The web controller

The web controller is the main page's on-screen pad, a keyboard or gamepad in a browser, a gamepad connected to
the Android app, or a phone used as a controller.

- **In the menus:** A chooses and B goes back, as on RetroPie. To use Batocera's own buttons instead (B chooses),
  turn off *Menu buttons (Batocera)* on the Controls page. Each device keeps its own choice. The arcade's own
  controllers always use Batocera's buttons.
- **In RetroArch games:** players 1 and 2 play as on RetroPie. The extra player joins as the next player without a
  controller (player 3 when two controllers are plugged in).
- **In emulators that run as their own program** (SDLPoP, for example): the web controller's player 1 or 2 presses
  the buttons of the arcade's own player 1 or 2 controller. That controller must be plugged in and the game must
  read it; otherwise the Controls page says "Not used". The extra player does nothing there. The game menu works in
  all of them, through Batocera's hotkeys.

### Speakers

- The volume and the mute stay after a restart, a shutdown and a power cut, whoever set them: the panel, or
  Batocera's own buttons and menus.
- A change made with Batocera's own controls is noticed within about 10 seconds, so one made just before a power
  cut can be lost. A change made in the panel is kept at once.
- While the speakers are muted, a sound output that comes up later (a TV or monitor switched on after the arcade,
  or another output chosen in Batocera's menu) is muted too.
- The mute is kept only while the panel's service runs. With the service switched off, or after going back to a
  version of the panel without this, Batocera starts unmuted as usual. Restarting or updating the panel keeps it.

### Other differences

- **Command line:** `arcade-panel-passwd` without `sudo`, because Batocera signs you in as root. Its help and
  messages say so too.
- **Logs:** `/userdata/system/logs/retropie-web.log`
- **Page texts:** the pages are shared with RetroPie. Where RetroPie's wording would be wrong, the arcade gives the
  pages Batocera's own:
  - the sentence before a game starts
  - the buttons line under *EmulationStation menus*, which follows the device's *Menu buttons* choice
  - the names of the menu buttons on the cabinet controls page, which follow Batocera's *Switch confirm & cancel
    buttons* setting (a change shows the next time the page is opened)
  - the cabinet controls page's message when the panel's game script is missing
  - the System page's question before a restart or shutdown during a game
- **About** says "(Experimental) Batocera compatible".

## Cabinet controls on Batocera

The page works as on RetroPie, and its targets mean the same:

- **EmulationStation (menus)** changes the menus. Batocera also builds every game's buttons from these settings,
  so games follow them too, unless *All platforms* sets that button for that controller type.
- **All platforms (default)** changes the buttons in games only, per controller type: two different controllers
  can have different buttons, and the menus stay as they are. A platform's own setting still wins.
- **Hotkeys in games** is per controller type too. In a game, the hotkeys of player 1's controller apply, because
  Batocera gives hotkeys to player 1 only, as RetroArch does on RetroPie.

Batocera keeps no per-controller settings for games, so the panel keeps them, and its game hook puts them in place
as each game starts and takes them away when it ends:

| Target on the page | Written to |
|---|---|
| EmulationStation (menus) | `/userdata/system/configs/emulationstation/es_input.cfg` |
| All platforms (default), Hotkeys in games | the panel's `/userdata/system/configs/retropie-web/controller-types.json` |
| A platform | `/userdata/system/configs/retroarch/<platform>.cfg`, which Batocera adds to RetroArch's settings for that platform |
| Button combinations | the panel's `state/combos.json` |

At a game's start, the game hook `/userdata/system/scripts/retropie_web` writes:

- each player's buttons into a RetroArch file for that game only,
  `/userdata/system/configs/retroarch/<platform>/<game>.cfg`, unless the game already has one of its own;
- player 1's hotkeys into Batocera's hotkey file `/userdata/system/configs/evmapy/any.keys`, unless there is one
  already.

Batocera's rules for hotkeys:

- A hotkey is always Hotkey plus one other button, and that button needs a function under *EmulationStation
  (menus)*, because Batocera names buttons that way.
- A button has one hotkey. Moving a hotkey onto a button replaces what that button did, and the hotkey that was
  there stays off until you give it a button again.
- If you later take a button's function away under *EmulationStation (menus)*, a hotkey on that button goes back to
  Batocera's own, and the page shows it that way.
- Fast forward is a toggle on Batocera.
- The hotkeys set in Batocera's own menu are what every controller type starts from.

EmulationStation uses a saved menu change at once; the first save may restart it once. As on RetroPie, nothing can
be saved while a game runs, and *Undo last save* puts the previous files back.

## The network share

Batocera shares its whole disk on the network, by default to anyone and with full rights. The panel hides its own
files there (its code, accounts and keys) from the very start of every boot. The rest of the share stays open.

To close it, turn on Batocera's security: EmulationStation > System Settings > Security > *Enforce security*.
Batocera then asks for a password on the share and for SSH.

While the panel's service is switched off, RetroArch's network control is off too, so nothing listens on its ports.

## Files and logs

Everything is in `/userdata/system/retropie-web`:

| Folder | What |
|---|---|
| `app/` | the panel (the same files as RetroPie's `/opt/arcade-panel`, plus Batocera's own modules) |
| `bin/` | Caddy, MediaMTX and the panel's scripts |
| `etc/` | settings made at install (`env.sh`, the Caddyfile, `mediamtx.yml`) |
| `state/` | accounts, paired devices, appearance, cabinet layout, settings, and the copy of the release for *Repair*. Hidden from the network share. |

Outside that folder:

- the service `/userdata/system/services/retropie_web`
- the game hook `/userdata/system/scripts/retropie_web`
- the Ports entry
- a block in `/boot/boot-custom.sh` that hides the panel's files from the share at boot, and mutes the speakers
  early when they were muted
- RetroArch's network settings in `batocera.conf`

The uninstall removes all of these. RetroArch's network settings are switched off rather than removed, so
RetroArch doesn't keep them on. The cabinet page's settings per controller type
(`/userdata/system/configs/retropie-web`) stay, like the accounts in `state/`, unless you add `--purge`.

`batocera-services status retropie_web` says whether the panel runs, and `batocera-services restart retropie_web`
restarts it.

## For developers

`arcade_platform.py` (next to `control.py`) decides at start whether the panel runs on RetroPie or Batocera. It
takes each platform-specific function from `platform_retropie.py` or from `batocera/app/batocera_platform.py`; its
docstring lists them and what each returns. `batocera/tools/seam_check.py` checks that both sides define all of them
with the same parameters, and that the shared files still run on RetroPie 4.8's Python 3.7.

Test VMs run on Linux with KVM, or on Windows in WSL2 (WSLg shows each VM's screen as a window):

| Tool | What |
|---|---|
| `tools/pc-vm.sh` | Batocera's PC version under QEMU: SSH on localhost:2222, the panel on :8070, WebRTC on 8189. `clone <n>` makes more copies, with their own ports, for testing in parallel. |
| `tools/pi-vm.sh` | Batocera's Pi 3 version under QEMU, without a screen: for the installer and the panel on ARM |
| `tools/vm_pads.py` | runs in a VM: arcade encoders and gamepads over uinput, pressed by commands |
| `tools/vm_session.sh` | runs a command signed in to a VM's panel, with a temporary account |
| `tools/es_api_check.py`, `play_check.py`, `accounts_check.py`, `game_pad_check.py`, `stream_check.mjs` | checks of the EmulationStation API client, playing, accounts, the web controller in games and the stream |
| `tools/fake_release.py` | serves a release from a folder, for testing updates |

The tools are left out of release ZIPs.
