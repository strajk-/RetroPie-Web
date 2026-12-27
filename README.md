<h1 align="center">RetroPie-Web</h1>

<p align="center">Watch and play your RetroPie or Batocera arcade from a browser or the Android app: on your TV, phone, tablet or PC, anywhere in your home network.</p>

<p align="center"><sub>An independent add-on for RetroPie, and for Batocera (experimental), not made by either project. Free software under the GPL-3.0.</sub></p>

<p align="center">
  <img src="https://raw.githubusercontent.com/strajk-/RetroPie-Web/main/docs/screenshots/overview.png" alt="The panel in a browser, with Kyo from The King of Fighters '97 live next to a Neo Geo controller, and a phone in handheld mode showing a fight between an on-screen joystick and the A, B, C and D buttons" width="100%">
  <br><sub>The main page in a browser, with a controller shaped like the running game's console (here a Neo Geo), and handheld mode on a phone.</sub>
</p>

<table align="center">
  <tr>
    <td><img src="https://raw.githubusercontent.com/strajk-/RetroPie-Web/main/docs/screenshots/cabinet-layout.png" alt="Admin Panel, Cabinet controls, step 1: the arcade's control panel drawn on screen" width="190"></td>
    <td><img src="https://raw.githubusercontent.com/strajk-/RetroPie-Web/main/docs/screenshots/cabinet-teach.png" alt="Cabinet controls, step 2: teaching the panel which wire is which button" width="190"></td>
    <td><img src="https://raw.githubusercontent.com/strajk-/RetroPie-Web/main/docs/screenshots/cabinet-assign.png" alt="Cabinet controls, step 3: the Neo Geo's A, B, C and D buttons set for player 1 and player 2" width="190"></td>
    <td><img src="https://raw.githubusercontent.com/strajk-/RetroPie-Web/main/docs/screenshots/retropie-menu.png" alt="Web Panel selected in EmulationStation's RetroPie menu, with its icon and description" width="190"></td>
  </tr>
  <tr>
    <td align="center"><sub>Cabinet controls 1 &middot; Layout</sub></td>
    <td align="center"><sub>Cabinet controls 2 &middot; Teach</sub></td>
    <td align="center"><sub>Cabinet controls 3 &middot; Assign</sub></td>
    <td align="center"><sub>Web Panel in the RetroPie menu</sub></td>
  </tr>
</table>

---

## Contents

- [What it does](#what-it-does)
- [Install](#install)
  - [1. Download](#1-download)
  - [2a. Install over the network](#2a-install-over-the-network)
  - [2b. Install with the SD card (no SSH)](#2b-install-with-the-sd-card-no-ssh)
  - [3. Sign in](#3-sign-in)
  - [Keep it in your home network](#keep-it-in-your-home-network)
  - [Updating](#updating)
  - [Removing](#removing)
  - [Batocera (experimental)](#batocera-experimental)
- [Playing](#playing)
- [On your phone](#on-your-phone)
- [On your TV](#on-your-tv)
- [Accounts](#accounts)
- [For administrators](#for-administrators)
- [When something goes wrong](#when-something-goes-wrong)
- [For developers](#for-developers)
  - [Folder layout](#folder-layout)
  - [How it fits together](#how-it-fits-together)
  - [Setting up](#setting-up)
  - [Deploying](#deploying)
  - [Making a release](#making-a-release)
  - [Trying the pages without a Pi](#trying-the-pages-without-a-pi)
  - [Things to keep in mind](#things-to-keep-in-mind)
- [License](#license)

---

## What it does

- See the arcade's screen live, with sound. While a game starts or closes and the stream is black for a few
  seconds, the page says what is happening, with a seconds counter: *Starting Super Mario World…*, *Going back
  to EmulationStation…*, *Restarting the stream…*
- Play on your TV with the Android app. It finds the arcade by itself and pairs with it once; after that the TV
  remote moves through the panel. It also runs on Android phones and tablets. See [On your TV](#on-your-tv).
- Play on your phone in handheld mode: the arcade's screen with the controls around it.
- Use your phone as a controller: scan a QR code and the phone shows only the controller, filling the screen.
  Cut it into pieces and put them where your thumbs are.
- Play with an on-screen controller shaped like the console that is running (28 of them, from the Atari 2600 to
  the N64), using the mouse, touch or keyboard. The PlayStation and N64 sticks can be dragged.
- Play with your own keyboard or gamepad: pick which player it is and set its buttons by clicking them. Analog
  sticks work as analog sticks in games. Several controllers on one screen each get a card with their own player.
- Start games from the browser: the arcade's games by system, with box art and search.
- Use the in-game buttons (back to the menu, save and load, RetroArch menu, reset) and the arcade's speakers
  (mute and volume).
- Give people accounts, as administrators or regular players. Administrators also get the Admin Panel: users,
  paired devices, the panel's name, logo and colour, the cabinet's controls, updates, and restarting or shutting
  down the arcade.
- Set up the cabinet's controls: draw the arcade's control panel, press its real buttons to teach it, then set
  what each button does by clicking. See [docs/cabinet-controls.md](docs/cabinet-controls.md).
- Open "Web Panel" in the arcade's RetroPie menu (on Batocera, under Ports): it shows the panel's address with a
  QR code, and manages users.
- Run it on Batocera too (experimental): see [Batocera](#batocera-experimental).

Sound in the stream needs PulseAudio or PipeWire on the arcade; the installer offers it.

---

## Install

You need a RetroPie arcade connected to the internet, and a Windows, Linux or Mac computer. For a Batocera arcade,
see [Batocera](#batocera-experimental) below.

### 1. Download

Open the [latest release](https://github.com/strajk-/RetroPie-Web/releases/latest) and download its
`RetroPie-Web-<version>.zip` (under *Assets*). Unpack it (on Windows: right-click it > *Extract All*).

Then install it in one of the two ways below.

### 2a. Install over the network

The arcade stays where it is.

1. On the arcade, switch on SSH (only once). In the RetroPie menu, go to *RASPI-CONFIG* > *Interface Options* >
   *SSH* > *Yes*. The controller works there.
2. On the computer, start the installer from the unpacked folder.
   - On Windows, double-click `install.cmd`. If Windows asks whether to run it, choose *Run*.
   - On Linux or Mac, open a terminal in the folder and type:

     ```
     bash install.sh
     ```
3. Answer its questions. The first one asks which system your arcade runs: press Enter for RetroPie (for Batocera,
   see [Batocera](#batocera-experimental)). For sound in the stream, press Enter if you're unsure. The arcade's
   password is `raspberry` on RetroPie unless you changed it; you don't see it as you type.
4. Wait a few minutes. The panel opens in your browser when it is done.
5. Restart the arcade (Start > Quit > Restart System). *Web Panel* is then in the RetroPie menu.

### 2b. Install with the SD card (no SSH)

1. Shut the arcade down (Start > Quit > Shutdown System), take out its SD card and put it in your computer. If
   the computer offers to format a drive, say no: that part of the card is the arcade's system.
2. Start the installer, as in [2a](#2a-install-over-the-network) step 2. It finds the card by itself, asks about
   sound and copies the panel onto the card.
3. Put the card back in the arcade and switch it on. Windows ejects the card for you; on Linux or Mac, eject it
   first.
4. Wait a few minutes. The arcade installs the panel by itself and shows its progress on the screen. At the end
   it shows the panel's address (write it down, or scan the QR code), then starts as usual.

If the installer doesn't find the card, type the card's drive (for example `E:`) when it asks for the arcade's
address. You can also name the card when you start the installer. On Windows:

```
install.cmd -SdCard E:\
```

On Linux or Mac, give the card's partition called `boot` or `bootfs`:

```
bash install.sh --sd-card /media/you/bootfs
```

### 3. Sign in

Open the panel's address in a browser on any device in the same network. It is a number like
`http://192.168.1.23/`, shown at the end of the install. If you lost it, the RetroPie menu's *Web Panel* entry
shows it, with a QR code to scan with your phone.

Sign in as `admin` with the password `admin`. You are then asked to choose your own password.

### Keep it in your home network

The panel uses plain HTTP, and whoever signs in controls the arcade. Never make it reachable from the internet,
so no port forwarding on your router.

Give other people their own account (Admin Panel > Users), as regular users unless they should change settings.

### Updating

Update with Admin Panel > System > *Update now*, or with the RetroPie menu's *Web Panel* entry > *Check for
updates*. Accounts and settings stay.

Panels installed before the System page existed update by installing again: download the ZIP of the
[latest release](https://github.com/strajk-/RetroPie-Web/releases/latest) and run the installer, over the
network or with the SD card.

### Removing

With the project folder on the arcade, run this there:

```
sudo ./install.sh --uninstall
```

To see all the installer's options:

```
bash install.sh --help
```

What the installer changes, and what was tested where, is in [docs/pi-setup.md](docs/pi-setup.md).

### Batocera (experimental)

Batocera support is experimental. The panel also runs on Batocera 44 and later, on a PC and on a Raspberry Pi 3, 4
or 5, with the same pages and the same app. It needs RetroPie-Web 1.5.0 or newer: older releases only install on
RetroPie.

- Install from a computer: start the installer as above and type `2` for Batocera when it asks which system the
  arcade runs. Batocera's root password is `linux`, unless you turned on its security.
- Or put the panel on Batocera's boot drive, the same way as the SD card above.
- In EmulationStation, the panel's menu is under *Ports*.

What else is different, and how to remove it, is in [batocera/README.md](batocera/README.md).

---

## Playing

### Starting games

The Games button lists the arcade's games by system, with box art and a search box. The switch next to the
search box shows them as cards or as a list. The list opens over the page you are on, so full screen, the stream
and handheld mode stay as they are.

Pick a game and press *Play on the arcade*. The list closes, EmulationStation closes and the game starts a few
seconds later. When you quit the game, EmulationStation starts again (about 10 seconds on a Pi 4) and opens on
its first system.

While a game is running, the top of the list names it and has *Back to menu* to quit it, after asking. The
*Play on the arcade* button then reads *Switch to this game*: it closes the running game and starts the new one.
As with Back to menu, save first if the game needs it.

The arcade prepares the game lists and small copies of the box art once, in the background. That takes a few
minutes for a few thousand games and never runs while a game is on. After that the page opens with everything at
once. Games without box art get a box of their own.

### The top bar

The top bar is the same on the main page and in handheld mode, and stays in full screen. The button next to full
screen hides it and gives its place to the picture (in handheld mode also to the controls), so with full screen on
only the game is left. To bring the bar back, click or tap the faint tab at the top edge, move the mouse to the very
top of the window, or press Esc or a TV remote's Back (the remote's arrows also reach the tab). Each device
remembers whether its bar is hidden. In a browser's full screen the browser keeps Esc for itself, so there the first
Esc leaves full screen and the second brings the bar back.

While a game runs, its *Game* menu has:

- *Back to menu*, to quit to EmulationStation
- *Save state* and *Load state*, and the save slot
- RetroArch's menu
- *Reset*

Back to menu and Reset ask first, since both lose what the game has not saved.

The ⋯ menu has the arcade's speakers (mute and volume) and the player. What you pick is remembered on that device.

- *Native Player*: the Android app plays the stream itself, with sound and less delay than a browser. It is the
  app's default. In a browser it is greyed out ("Only in the App").
- *Browser view*: the stream as a web browser plays it, in one of three modes:
  - *Low latency* (WebRTC): minimal delay, with sound.
  - *Video no sound* (MJPEG): works in every browser. Use it when Low latency doesn't connect.
  - *Video with sound* (HLS): stream and sound run a few seconds behind, so it's not good for playing.

### Input lag

In Low latency, the stream's status on the main page shows the input lag: the time from a press to
the change it makes on your screen. That is what you feel when you play: the arcade reacting, the stream, the
network and your screen together. In handheld mode it is in the ⋯ menu's *Stream* heading.

It is measured on the picture, from your own presses. A press counts when the picture was still just before it,
and the readout is the middle of your last presses that counted, from the third on. Menus and a character standing
still give the most readings; a game whose screen never stops moving gives few. The network's own share, usually
a few ms, is in the status's tooltip.

### Sound

The stream's sound starts on at 50%. The sound button and the volume slider next to it are remembered in your
browser. Some browsers only allow sound after your first click or key press on the page; it then comes on by
itself.

The arcade's own speakers are separate: *Arcade speakers* in the ⋯ menu.

### Keyboards and gamepads

The controller icon next to *Games* opens *Controls*, on the main page and in handheld and controller mode. It
appears over the page you are on, so full screen and the stream stay as they are. Switch each keyboard or gamepad
on or off, choose its player (P1, P2 or the next free one) and set its buttons: click one, then press the
key or controller button for it. The settings stay in your browser; nothing changes on the arcade. A gamepad
appears in the list once you press a button on it, because browsers only show a controller to a page after it has
been used. Opened over the panel, the page lists the controllers the panel already knows.

On a Batocera arcade, the page also has *Menu buttons (Batocera)*. On (the default), A chooses and B goes back in
the arcade's menus, as on RetroPie. Off, this device uses Batocera's own buttons, where B chooses.

The same page tests the device you pick:

- The top shows it as the browser sees it: every button with its value, the sticks and their axes, its USB ID.
- The panel's buttons light up as you press them.
- The arcade confirms each press: its console drawing lights up, with where the press would go (EmulationStation,
  or RetroArch player 1 or 2) and the round trip in ms. A log lists the last presses. Nothing is pressed on the
  arcade, so you can test while someone plays.
- *Show as* draws another console instead of what the arcade runs, to see how its games read your buttons
  (Neo Geo's A is the RetroPad's B, for example) without starting one.

Several controllers on one screen each get a card in the Controller panel. The first one to press a button joins the
main card, with the keyboard and the drawn buttons, and plays the panel's choice (P1 at first). The next one gets a
card of its own beside it, with the next free player: P2, then Extra. Each card's drawing lights up for its own
controller and shows the console that is running. Two controllers never share a player, so choosing P1 on the P2
card swaps the two. A change on the Controls page swaps the same way, and so does changing the panel's choice on
another screen. A player you choose for a controller is kept for next time, as long as nobody else has it then. When
the main card's controller is unplugged, the next one moves onto it and keeps its player; a fourth controller waits
until a player is free.

In games both sticks are analog. The left stick also works as the D-pad, except in N64 games. PlayStation games
get a DualShock, which starts in digital mode like the real one: games that use the sticks switch it to analog,
or press ANALOG on the drawing (L1 + R1 + Select).

The default keys and gamepad buttons, by their place on a Super Nintendo-style pad. Each button on the panel's
drawn controller also shows its key.

| Button | Keyboard | Gamepad (Xbox names) |
|---|---|---|
| D-pad | arrow keys | D-pad, left stick |
| A (right) | X | B (right) |
| B (bottom) | Z | A (bottom) |
| X (top) | S | Y (top) |
| Y (left) | A | X (left) |
| L, R | Q, W | LB, RB |
| L2, R2 | E, R | LT, RT |
| L3, R3 | D, F | left stick, right stick (pressed) |
| Select, Start | Left Shift, Enter | View, Menu |

---

## On your phone

### Phone as a controller

The phone button at the top shows a QR code. Scan it with your phone: the phone signs in as you, without a
password, and shows the controller of the console that is running, as big as the screen allows. Choose P1, P2 or
Extra at the top.

Friends can scan the same code while the window is open; closing the window ends the code. Phones signed in this
way can play but can't change settings, even when an administrator showed the code.

If a phone can't open the address, switch the window to *IP address*. Many phones don't know the arcade's name.

To use the device you're on as the controller, press *Use this device as a controller* in the same window.

### Arranging the controls

*Arrange the controls* in the ⋯ menu splits the controller into its parts: D-pad, face buttons, Select and Start,
and shoulder buttons. Drag each part where you want it and resize it with its round handle, for example the D-pad
in the bottom left corner and the buttons on the right.

The arrangement is saved on that phone only, for each console and each way you hold the phone. *Whole
controller* puts it back together.

### Handheld mode

The *Handheld* button at the top of the main page (or of the controller page) shows the arcade's screen on the
phone or tablet, with the controls around it like a Game Gear:

- Sideways: the stream in the middle, the D-pad on the left, the buttons on the right.
- Upright: the stream on top.

You can arrange the controls on top of the stream too. That arrangement is kept apart from the plain
controller's.

The speaker button and the volume slider next to it control this device's sound, the same setting as on the main
page. The slider only shows where the bar has room; on a phone, use its volume keys. The ⋯ menu has the stream
modes (as on the main page), and at its top the arcade's own speakers, whether or not handheld mode is on.

Opened from the main page, handheld mode appears over it and the back arrow closes it again, so full screen stays
on. Loading a new page always ends full screen. The main page's own stream pauses meanwhile. On the controller
page opened by itself, the back arrow in full screen opens the main page over it in the same way.

---

## On your TV

The RetroPie-Web app shows the panel on Android TV (a TV with Android TV or Google TV built in, or any box or stick
that runs it) and on Android phones and tablets. It finds the arcades on your network by itself, and the TV remote
moves through the panel. An arcade lets the app in only after an administrator has paired it (see
[Pairing](#pairing)); from then on the app opens the panel signed in. It needs RetroPie-Web 1.4.0 or newer on the
arcade: older panels aren't found on the network, can't pair, and the remote can't move through them. How it works
and how to build it: [android/README.md](android/README.md).

### Installing the app

Every release carries the app as `RetroPie-Web-App-<version>.apk`, under *Assets* on the
[latest release](https://github.com/strajk-/RetroPie-Web/releases/latest). Because the app isn't in the Play Store,
Android first asks whether the app you open the APK with may install apps: allow it.

- On a TV: with a downloader app from the TV's app store, open the release page and pick the APK. Or copy the APK
  onto a USB stick and open it with a file manager on the TV. From a computer with
  [adb](https://developer.android.com/tools/adb): `adb install RetroPie-Web-App-<version>.apk`.
- On a phone or tablet: download the APK in the browser and open it.

### Pairing

The first time you choose an arcade, the app shows a 4-digit code for 5 minutes. An administrator enters it in the
panel under *Admin Panel › Devices* (see [Paired devices](#paired-devices)), and the app opens the panel. From
then on it opens signed in. An arcade that doesn't show up by itself can be added by its address.

### The remote

The arrows move a ring over the panel's buttons, and OK presses the one under it. Menus, dialogs and layers such as
Games take the ring when they open. Back goes one step at a time: it closes what is open, then brings back a hidden
top bar, then leaves full screen, and last asks before leaving the arcade. On the volume slider, Up and Down change
the volume. In the app's list of arcades, hold OK (or press Menu) for an arcade's options.

Keyboards and game controllers connected to the TV stay the arcade's controllers, as in a browser: each
controller gets a card with its own player (see [Keyboards and gamepads](#keyboards-and-gamepads)).

### Updates

The app's version shows at the top right of its list of arcades. When a newer one is out, it reads *Update to
x.y.z*: choose it to see what changed and install it. The same list also installs an earlier version, as long as
it has the same first number (from 2.0.0 there is no going back to 1.x).

---

## Accounts

### Administrators and regular users

Each account is an administrator or a regular user. Regular users watch, play and use the in-game buttons.
Administrators also get the Admin Panel button, with Users, Devices, Appearance, Cabinet controls and System.
Like Controls, it opens over the main page, so full screen stays on.

On the Users page, administrators add people, change roles, reset passwords and remove accounts. A new account
gets a password, or a one-time password that must be changed at the first sign-in.

Everyone can change their own password in the account menu. Changing a password signs that account out
everywhere.

### Signing in

You stay signed in until the browser closes, or 30 days with "Keep me signed in". Five wrong passwords in ten
minutes block signing in from that address for a minute.

### Paired devices

A TV, phone or tablet with the RetroPie-Web app ([On your TV](#on-your-tv)) has no password: it gets in only after
an administrator pairs it. When you choose an arcade in the app, it shows a 4-digit code for 5 minutes; an
administrator enters that code under Admin Panel › Devices, and only then does the app open the panel. From then on
it opens signed in, until an administrator unpairs it.

A newly paired device is always a regular user. On the Devices page, administrators can rename devices, make one
an administrator, unpair them, or turn down a device that is waiting to pair. Unpairing signs the device out at
once, together with the phones that joined through its QR code. Forgetting the arcade in the app also unpairs it.

### On the arcade's command line

Accounts can also be managed on the arcade itself, over SSH or with a keyboard:

```
sudo arcade-panel-passwd USERNAME [--admin|--user]   # add an account, or change its password
sudo arcade-panel-passwd --role USERNAME admin|user  # change the role
sudo arcade-panel-passwd --list                      # or --delete USERNAME
```

On Batocera, leave out `sudo`: Batocera signs you in as root.

---

## For administrators

### Appearance

Admin Panel > Appearance sets the panel's name, logo, tab icon and accent colour. The logo appears at the left
of the top bar, in a square, and on the sign-in page. The name appears on the sign-in page and in the browser
tab.

Clicking the logo in the main page's bar opens *About*, with the installed version and links to the project.

### System and updates

Admin Panel > System shows the installed version and whether a newer release is out, with *Update now*. An
update takes a few minutes and keeps accounts and settings. It can't start while a game is running. A progress
bar shows the download and each step of the install, with a running clock.

If an update fails, or the panel doesn't start after it, the previous version is put back by itself. If the
arcade loses power during an update, that happens at its next start.

*Put back* returns to the version before the last update, and *Repair* installs the current version again. Both
are on this page and in the RetroPie menu's *Web Panel* entry, which works on the arcade itself even when the web
panel doesn't.

If the arcade has no internet but your computer or phone does, download the release's ZIP there and pick it with
*Choose ZIP*. The browser sends it to the arcade.

The same page restarts EmulationStation, restarts the arcade or shuts it down. Each asks first, and says so when a
running game would close without saving. In the app, restarting or shutting down the arcade takes you back to the
list of arcades, where it shows as offline until it is back.

---

## When something goes wrong

### Installed from the SD card, but no panel

The card has a file `arcade-panel-install.log` that says why; usually there was no internet. The arcade tries
again at its next two starts.

### Low latency stays black, the other modes work

You probably opened the panel by a name such as `retropie.local`. That name can lead the browser to the arcade's
IPv6 address, which the low-latency stream (WebRTC) cannot use. This was seen in Firefox. Open the panel by its
number address instead; the RetroPie menu's *Web Panel* entry shows it.

To keep using the name, make the arcade announce it over IPv4 only. Set these in
`/etc/avahi/avahi-daemon.conf`:

```
use-ipv6=no
publish-aaaa-on-ipv4=no
```

Then restart the service:

```
sudo systemctl restart avahi-daemon
```

### The address stopped working after switching between Wi-Fi and a cable

The arcade usually gets a different address on each. The RetroPie menu's *Web Panel* entry shows the current
one. The panel notices the change by itself, and low latency works again about 10 seconds after the switch.

### An update went wrong

It normally undoes itself (see [System and updates](#system-and-updates)). If the panel still doesn't work, use
*Web Panel* > *Put back the previous version* or *Repair* in the RetroPie menu, or run this over SSH:

```
sudo arcade-panel-recover --previous
```

If nothing else helps, run the installer again from a PC.

### The stream is frozen or black

Switch the stream mode in the ⋯ menu, or reload the page.

### The controller does nothing

The title of the controller card says whether it is connected.

### EmulationStation is gone and the screen is black

Run this on the arcade to bring it back:

```
sudo systemctl restart getty@tty1
```

### Logs

The services' logs, and the panel's own view of connected browsers and the running game, on the arcade:

```
journalctl -u arcade-control      # also -u arcade-capture, -u mediamtx, -u caddy
curl 127.0.0.1:8890/status
```

---

## For developers

### Folder layout

| Path | What it is |
|---|---|
| `install.cmd`, `install.sh` | The installers: from Windows (`install.cmd` runs `tools/install.ps1`), from Linux or macOS, or on the arcade itself (`install.sh`). Over the network, or onto the SD card (then `tools/sd-card.sh` installs it when the arcade starts). |
| `pi/` | Every file the project installs on the Pi, at its real path: `pi/opt/arcade-panel/control.py` is `/opt/arcade-panel/control.py`. |
| `android/` | The app for TVs, phones and tablets: finds arcades on the network, pairs with them, and shows the panel. See [android/README.md](android/README.md). |
| `pi/opt/arcade-panel/www/index.html` | The main page: stream, controller, in-game buttons, speakers. |
| `pi/opt/arcade-panel/control.py` | Backend: sign-in, virtual gamepad, RetroArch control, audio API, MJPEG stream, game detection, starting games, updates, power. |
| `pi/opt/arcade-panel/arcade_platform.py` | Which system the panel runs on, and that system's side of everything the panel does its own way there (the list of those names is in the file). |
| `pi/opt/arcade-panel/platform_retropie.py` | The RetroPie side of `arcade_platform.py`: RetroPie's files, processes and services. |
| `pi/opt/arcade-panel/cfgfiles.py` | Reading and changing RetroArch-format config files, for the cabinet controls. |
| `pi/opt/arcade-panel/accounts.py` | The account file's format, shared by the panel, `arcade-panel-passwd` and the menu entry. |
| `pi/opt/arcade-panel/devices.py` | The paired devices' file (`/etc/arcade-panel/devices`, root only): names, roles, and each device's key as a hash. |
| `pi/opt/arcade-panel/library.py` | The Games page's data: EmulationStation's systems and game lists, and box art thumbnails (made in helper processes it also runs as). |
| `pi/opt/arcade-panel/play.sh` | Runs a game started from the browser, then the next one if you switched games meanwhile, then EmulationStation. |
| `pi/opt/arcade-panel/update.py` | Finds, downloads, checks and installs releases, for the System page and the menu entry. |
| `pi/opt/arcade-panel/VERSION` | The installed version. `git archive` fills it in from the release's tag. |
| `pi/opt/arcade-panel/menu/` | "Web Panel" in the RetroPie menu: the program, its launcher and icon. |
| `pi/usr/local/bin/arcade-capture-run.sh` | Screen + sound capture (ffmpeg) feeding MediaMTX. |
| `pi/usr/local/sbin/arcade-panel-recover` | At start-up, after an update that was cut off: finishes the package install and puts back the previous version. |
| `pi/opt/arcade-panel/www/login.html` | The sign-in page, and choosing a new password. |
| `pi/opt/arcade-panel/www/users.html` | Users page (administrators): add and remove accounts, roles, password resets. |
| `pi/opt/arcade-panel/www/devices.html` | Devices page (administrators): pair the app with a code, rename devices, roles, unpairing. |
| `pi/opt/arcade-panel/www/appearance.html` | Appearance page (administrators): the panel's name, logo, tab icon and accent colour. |
| `pi/opt/arcade-panel/www/pad.html` | The phone controller: the drawn pad, Arrange, handheld mode with the stream, and the in-game menu. |
| `pi/opt/arcade-panel/www/games.html` | Games: the game list, and starting a game on the arcade. |
| `pi/opt/arcade-panel/www/system.html` | System page (administrators): version and updates, restart and shut down. |
| `pi/opt/arcade-panel/www/controls.html` | Controls: each keyboard and gamepad's settings, and a test of what it sends and what the arcade received. |
| `pi/opt/arcade-panel/www/stream.js` | The input lag readout, shared by the main page and handheld mode. |
| `pi/opt/arcade-panel/www/controls.js` | The browser's controls: RetroPad buttons, default keys and gamepad buttons, the saved Controls settings. Shared by the main page and Controls. |
| `pi/opt/arcade-panel/www/admin.css` | The Admin Panel bar shared by Users, Appearance, Cabinet controls and System. |
| `pi/opt/arcade-panel/www/admin.js` | The Admin Panel pages as a layer over the main page: Close, the tabs and Esc. |
| `pi/opt/arcade-panel/www/appearance.js` | Applies those on every page, the sign-in page included (served at `/auth/appearance.js`). |
| `pi/opt/arcade-panel/www/setup.html` | Cabinet controls: layout editor, teaching, button mapping. |
| `pi/opt/arcade-panel/www/platforms.js`, `platforms.css` | The console pad drawings, shared by the main page, the phone page and Cabinet controls. |
| `pi/opt/arcade-panel/www/bar.css` | The top bar's look, shared by the main page and the controller page so both bars stay identical. |
| `pi/opt/arcade-panel/www/bar.js` | Hiding the top bar and bringing it back, on the main page and the controller page. |
| `pi/opt/arcade-panel/www/tv.js` | The TV remote in the app: the ring, the arrows, OK and Back. Loaded by every page (served at `/auth/tv.js`); in a browser it does nothing. |
| `pi/etc/caddy/Caddyfile` | Web server config: everything except the login page needs a session. |
| `pi/etc/avahi/services/retropie-web.service` | Announces the panel on the network (`_retropie-web._tcp`), so the app finds the arcade by itself. |
| `pi/etc/default/arcade-panel.example` | Optional machine settings (user, display, audio output, frame rate, which controller to copy). |
| `tools/deploy.ps1`, `tools/pull.ps1` | For developing on Windows: send changes to the Pi / copy the Pi's versions back. |
| `tools/deploy.sh` | The same deploy, for Linux and macOS. |
| `tools/package-source.ps1` | Packs the whole project folder into a backup ZIP in `backup\`, git-ignored files such as `secrets\` and `local\` included. |
| `docs/pi-setup.md` | What the installer sets up on the Pi, and what was tested where. |
| `docs/controller-layouts.md` | How the per-console controllers work and how to add one. |
| `docs/cabinet-controls.md` | How the cabinet controls page works and which files it changes. |
| `docs/screenshots/` | The screenshots at the top of this page and of [android/README.md](android/README.md). |
| `LICENSE` | The GNU General Public License v3.0, under which the project is published. |
| `tools/config.example.psd1` | Template for the connection settings in `local\config.psd1`. |
| `local/` | Your machine: connection settings and private notes. Ignored by git, never shared. |
| `secrets/` | The app's release signing key and its password. Ignored by git, never shared; keep a copy (the backup ZIP has it). |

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
            ├─ speakers: wpctl (PipeWire), pactl (PulseAudio) or amixer (ALSA)
            ├─ games: reads es_systems.cfg and the game lists; starts a game by closing ES and typing
            │         the system's command, then "emulationstation", into ES's console (tty1)
            └─ updates: GitHub's latest release -> its install.sh, in a unit of its own (systemd-run)
```

The app (`android/`) shows the same pages. It finds arcades by their network announcement (`_retropie-web._tcp`,
through Avahi), and once paired it signs in with its own key at `/auth/device`.

Only Caddy (port 80) and the WebRTC media port (8189) are reachable from the network; everything else listens on
127.0.0.1. The RetroArch UDP ports are firewalled to the Pi itself (`arcade-firewall.service`).

Passwords are stored only as bcrypt hashes in `/etc/arcade-panel/login`, readable by root. Appearance uploads
are checked by their content and kept in `/var/lib/arcade-panel/appearance/`. SVGs are served so that scripts in
them cannot run.

The services on the Pi are `caddy`, `mediamtx`, `arcade-control`, `arcade-capture` (started by MediaMTX),
`arcade-firewall` and `wifi-keepalive`.

### Setting up

The release ZIP holds only what users need. The tools below are in the repository:

```
git clone https://github.com/strajk-/RetroPie-Web.git
```

Copy `tools/config.example.psd1` to `local/config.psd1` and fill in the machine's address, SSH user and key.

### Deploying

See what would change, then send it (Windows PowerShell):

```powershell
.\tools\deploy.ps1 -DryRun
```

```powershell
.\tools\deploy.ps1
```

On Linux or macOS, run `tools/deploy.sh --dry-run`, then `tools/deploy.sh`. They use the same settings file.

Deploy sends only the files that differ, keeps each replaced file's owner and mode, and restarts only what needs
it. It doesn't restart `arcade-control` while someone has the panel open, since that would drop their
controller; add `-Force` (`--force`) to do it anyway. After a change to a page, reload it with Ctrl+F5.

If something was changed directly on the Pi, bring it back here first:

```powershell
.\tools\pull.ps1
```

Both PowerShell scripts take `-Config <file>` to use another settings file, for example for a second machine.

### Making a release

Tag the release (`git tag v1.2.3`, then push the tag), build the ZIP and attach it to a new release of that tag
on GitHub. The ZIP leaves out the files marked `export-ignore` in `.gitattributes`, and gets the tag written
into `VERSION`:

```powershell
git -c core.autocrlf=false archive --format=zip --prefix=RetroPie-Web-1.2.3/ -o RetroPie-Web-1.2.3.zip v1.2.3
```

Keep the name `RetroPie-Web-<version>.zip`: the panel's updater looks for a ZIP whose name starts with
`RetroPie-Web-`.

Every release also carries the app, even one where the app didn't change, because the app looks for its updates in
the latest release only. Build it in `android\` with `.\gradlew.bat assembleRelease`, which signs it with the
project's key from `secrets\` (not in the repository; see [android/README.md](android/README.md)), and attach
`app\build\outputs\apk\release\app-release.apk` as `RetroPie-Web-App-<app version>.apk`. The app's version is
`appVersion` in `android/app/build.gradle.kts` and only goes up when the app changes. Its changes go in the release
notes under a heading starting with *App*, such as `## App 1.0.1`, where the app's version list finds them.

### Trying the pages without a Pi

Serve the folder and open http://127.0.0.1:8099. The controls draw and react, but there is no stream or
connection.

```powershell
python -m http.server 8099 -d pi\opt\arcade-panel\www
```

### Things to keep in mind

- `deploy.ps1` and `deploy.sh` never write to `~/RetroPie`, which on some machines holds the ROMs on another
  drive. Only `install.sh` puts one file there: the menu entry's launcher, `retropiemenu/webpanel.sh`.
- Never open the screen for capture (the vc4 DRM device) while no program owns the display, for example while a
  game starts or quits. The capture would take over the display and EmulationStation would die. The capture
  script waits until one program has owned the screen for 0.6 s, and checks again right before opening it.
  `control.py` only reads who owns it.

---

## License

RetroPie-Web is free software under the [GNU General Public License v3.0](LICENSE). You may use, change and
share it, and versions you share must stay under the same license.

It is not part of RetroPie and not made by the RetroPie project. The installer downloads Caddy (Apache-2.0) and
MediaMTX (MIT) from their official releases; their code is not in this repository.
