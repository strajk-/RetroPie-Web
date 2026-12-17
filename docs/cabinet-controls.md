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
2. Click a function, then click its control on the drawing, or press it on the cabinet. Esc cancels, Delete
   clears it. For the D-pad, click a stick to set all four directions at once.
3. *Copy Player 1 to Player 2* gives player 2 the same buttons.

---

## Saving and undoing

Nothing changes on the arcade until you click *Save to the arcade*.

- Games use the new buttons from their next start.
- The menus need EmulationStation restarted. After such a save, a *Restart EmulationStation* button appears;
  the arcade's screen goes black for a few seconds while it restarts.
- *Undo last save* puts everything back as it was before the last save.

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

On a platform, player N is the controller RetroArch puts on port N. Controllers are numbered by USB port, unless
the platform's config sets `input_playerN_joypad_index`.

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

### How inputs are numbered

RetroArch (udev driver) and EmulationStation (SDL) number buttons and axes from the device's capabilities.
`control.py` computes both (`input_indices`), following RetroArch 1.19's `udev_joypad.c` and SDL's Linux
joystick code. For the usual arcade encoders both give the same numbers.

Hats are `h0up`… in RetroArch, and SDL hat masks (1 up, 2 right, 4 down, 8 left) in EmulationStation.
