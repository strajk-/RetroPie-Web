# Cabinet controls

Set up the arcade's own sticks and buttons from the panel: what each one does in EmulationStation's menus, as a
hotkey in games, and on each platform. Use it when a button does the wrong thing, or to change what it does.

To open it, sign in as an administrator, click *Admin Panel* at the top right, then *Cabinet controls*.

---

## 1. Layout: draw your control panel

1. Under *Start from*, pick the preset closest to your cabinet (for example *Two players: stick, 6 buttons,
   Start + Coin*) and click *Use*.
2. Drag the sticks and buttons to where they are on your cabinet. Click one to rename it, change its colour, set
   its player or remove it. *Add* puts in another stick or button.

The drawing is saved on the arcade as you go. The arcade keeps working normally in this step.

---

## 2. Teach: press the real buttons

In this step the panel learns which wire on the cabinet's controller boards is which button.

1. Click *Teach all controls*.
2. Press each control when the panel asks for it ("Press Player 1 · red button", "Push Player 1 stick UP").
   *Skip* leaves one out, *Stop* ends.

*Only the missing ones* teaches what is not taught yet. *Teach* next to a control in the list does just that one.

Once taught, a control lights up on the drawing whenever it is pressed, and its coloured dot shows which
controller board it is wired to. The *2 controllers* button at the top right lists those boards.

---

## 3. Assign: set what each control does

1. Under *Set up*, choose what to change:
   - *EmulationStation (menus)*: the buttons for moving through the menus.
   - *Hotkeys in games*: leaving a game, the RetroArch menu, saving and loading, reset, pause, fast forward.
     Hold the *Hotkey* button, then press one of the others.
   - *All platforms (default)*: the buttons in every game, unless a platform has its own.
   - One platform, such as *Neo Geo*: that console's own button names (A, B, C, D) and a column per player.
     "(default)" means the platform uses the setting under *All platforms*.
2. Click a function, then click its control on the drawing, or press it on the cabinet. Esc cancels; the × in a
   setting clears it (on a platform: back to the default). For the D-pad, click a stick to set all four
   directions at once.
3. On a platform, a function your cabinet has no button for can be a combination of two: click it, hold the first
   button (Coin, say), press the second, and let go. The setting shows "Coin + Top 1". See
   [Button combinations](#button-combinations).
4. *Copy Player 1 to Player 2* gives player 2 the same buttons, combinations included.

---

## Saving and undoing

Nothing changes on the arcade until you click *Save to the arcade*.

- Games use the new buttons from their next start.
- The menus need EmulationStation restarted. After such a save, a *Restart EmulationStation* button appears;
  the arcade's screen goes black for a few seconds while it restarts.
- *Undo last save* puts everything back as it was before the last save.

---

## Button combinations

For consoles with more buttons than the cabinet, such as the PlayStation's L2 and R2 on a 6-button panel: two
buttons held together press one more.

- **The first button waits.** In "Coin + Top 1", Coin waits a moment for its partner. Pressed and let go alone, it
  still does its own job; held alone for half a second, it is held in the game too. Top 1 never waits.
- **Shortcuts keep working.** Another button pressed while the first one waits sends it first, so a hotkey such as
  Coin + Start still quits the game.
- **Where they work:** in games of that platform that run in RetroArch (RetroPie's emulators whose names start
  with `lr-`), with RetroArch's usual `udev` controller driver. Standalone emulators get the cabinet as it is.
- Up to 8 combinations per controller and platform, of two buttons each (not the stick).

The first time combinations are saved, the panel adds one line to RetroPie's launch scripts (see below).

---

## Good to know

- While Teach or Assign is open, the arcade ignores its own controls, so nothing starts by accident. They work
  again as soon as you switch to Layout, close the page or switch to another tab, and after 2 minutes without a
  press (click *Resume* to go on).
- Quit the game first: saving and teaching wait until no game runs.
- Two identical controller boards share the EmulationStation and default settings, because RetroPie keeps those
  per type of controller. Platform settings are per player.
- Running EmulationStation's own *Configure Input* afterwards resets the hotkeys set here.

---

## How it works

What the page reads and writes on the arcade.

### Where the settings go

The panel keeps no copy of the mappings. It reads RetroPie's files every time and writes only what changed, so
changes made in EmulationStation's or RetroArch's own menus show up here too. Paths are under
`/opt/retropie/configs/`.

| Setting | File | Notes |
|---|---|---|
| EmulationStation (menus) | `all/emulationstation/es_input.cfg` | per controller type; read when ES starts |
| Hotkeys, All platforms (default) | `all/retroarch-joypads/<controller name>.cfg` | RetroArch's profile for that controller type |
| One platform | `<system>/retroarch.cfg`, `input_playerN_*` | overrides the default |
| The drawing and what was taught | `/var/lib/arcade-panel/cabinet.json` | the panel's own file |
| Button combinations | `/var/lib/arcade-panel/combos.json`, plus `input_playerN_<button>_btn` | the panel's own file; the setting points at an extra button (below) |
| Launch hooks (combinations only) | `all/runcommand-onstart.sh`, `all/runcommand-onend.sh` | one line each, marked `# arcade-panel: button combinations` |

On a platform, player N is the controller RetroArch puts on port N. Controllers are numbered by USB port, unless
the platform's config sets `input_playerN_joypad_index`.

On Batocera the targets mean the same, but the page writes Batocera's files instead, and keeps the settings per
controller type in a file of its own: see [batocera/README.md](../batocera/README.md#cabinet-controls-on-batocera).

### Safety

- Saving, undo, teaching and the EmulationStation restart are refused while a game runs. With
  `config_save_on_exit` on, RetroArch rewrites a platform's file when the game quits.
- Every save first copies the files it changes to `/var/lib/arcade-panel/backups/<time>/`, and the last 20 are
  kept. *Undo last save* restores the newest and removes it.
- Only input settings can be written. Keys and values are checked against strict patterns
  (`input_playerN_<button>_btn|axis`, `input_<button|hotkey>_btn|axis`, EmulationStation input names). Files
  keep their owner and mode and are replaced atomically.
- Teach and Assign grab the controllers (EVIOCGRAB). They are let go:
  - at once when the page leaves those steps, goes to the background or closes, and when a game starts;
  - within about 10 s if the page vanishes without saying so;
  - after 2 minutes without a press.

### How combinations reach the game

RetroArch binds each RetroPad button to one input, never to two at once, so the panel does the combining:

1. Saving a combination stores its two buttons in `combos.json` and gives it one of 8 extra buttons (codes
   `BTN_TRIGGER_HAPPY1`-`8`). The platform's RetroArch config binds the function to that button's number: 12 to 19
   on a 12-button encoder.
2. RetroPie's launcher runs `runcommand-onstart.sh` just before the emulator starts. The panel's line there asks
   `control.py` (`/internal/game-start`, on `127.0.0.1:8890` only: Caddy does not forward it). For a platform with
   combinations and an `lr-` emulator, the panel then:
   - makes a copy (uinput) of every joystick: same name and ids, so all RetroArch and EmulationStation settings
     apply, plus the extra buttons;
   - lets only root open the real encoders for this game (their group and other permissions come off, which also
     masks logind's ACL), so RetroArch, which takes the lowest free slot in sysfs order, finds the copies in their
     places;
   - grabs the real encoders and passes every press on to the copies, turning the pairs into the extra buttons.
     The web controller's own pad (an extra joystick) is held back meanwhile; games get the web controller through
     the network pad anyway.
3. `runcommand-onend.sh` (or, failing that, the panel noticing the game has ended) gives the encoders back their
   permissions and removes the copies.

If the panel is not running, the hook just fails quietly: RetroArch gets the real encoders and only the
combinations are missing. The permissions to put back are noted in `/var/lib/arcade-panel/takeover.json` before
they change; when the panel starts again it puts them back, or, if the same game is still running, takes the
controllers over again (the new copies fill the slots the old ones left). Uninstalling removes the hook lines.

### How inputs are numbered

RetroArch (udev driver) and EmulationStation (SDL) number buttons and axes from the device's capabilities.
`control.py` computes both (`input_indices`), following RetroArch 1.19's `udev_joypad.c` and SDL's Linux
joystick code. For the usual arcade encoders both give the same numbers.

Hats are `h0up`… in RetroArch, and SDL hat masks (1 up, 2 right, 4 down, 8 left) in EmulationStation.
