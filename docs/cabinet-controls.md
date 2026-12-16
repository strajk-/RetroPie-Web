# Cabinet controls (setup.html)

The page behind the joystick icon in the panel's top bar sets up the arcade's own controls: what each physical
stick and button does in EmulationStation, in RetroArch's hotkeys and on every platform. Three steps:

1. **Layout.** Drag sticks and buttons into the shape of the control panel (or start from a preset), name them,
   colour them and say which player they belong to. Saved on the Pi as you go (`/var/lib/arcade-panel/cabinet.json`).
2. **Teach.** The page asks for each control in turn ("Press Player 1 · red button (Top 1)", "Push Player 1 stick
   UP") and records which encoder and which input it is. The encoders are listed with their USB port and the
   RetroArch player they are.
3. **Assign.** Pick EmulationStation, Hotkeys, All platforms (default) or one platform, click a function and
   then its control (on the drawing or on the cabinet). Platforms show their console's own button names
   (Neo Geo A–D, Mega Drive A/B/C/X/Y/Z…) and have one column per player; "Copy Player 1 to Player 2" matches
   controls by name. Above the drawing, the selected platform's own pad is shown once per player (EmulationStation's
   pad for the menus, the RetroPad for the defaults): pressing a cabinet control lights it on your drawing and on
   that pad, so you see which console button it is. Clicking a button on that pad picks it as the function to set.
   Save writes the files below; Undo last save puts them back.

The button at the top right ("2 controllers") explains what the cabinet's controllers (encoder boards) are and
which USB port and player each one is. In step 1 the page only watches the controllers: taught controls light up
when pressed while the arcade keeps working normally.

## Where the settings go

The panel keeps no copy of the mappings: it reads RetroPie's files every time and writes only what changed, so
changes made in EmulationStation's or RetroArch's own menus simply show up.

| Setting | File | Notes |
|---|---|---|
| EmulationStation (menus) | `all/emulationstation/es_input.cfg` | per controller type; read when ES starts, hence the *Restart EmulationStation* button |
| Hotkeys, All platforms (default) | `all/retroarch-joypads/<controller name>.cfg` | RetroArch's profile for that controller type |
| One platform | `<system>/retroarch.cfg`, `input_playerN_*` | overrides the default; "(default)" in the page means it has no own setting |

- Controllers of the same type (same name, e.g. two identical encoders) share the EmulationStation and default
  settings: those files are per type, and the page shows the setting on every control with that input number.
- On a platform, player N is the controller RetroArch puts on port N: controllers are numbered by USB port,
  unless the platform's config sets `input_playerN_joypad_index`.
- EmulationStation's own *Configure Input* regenerates RetroArch's profile for that controller from its menu
  settings, which also resets the hotkeys set here.

## Safety

- Saving, undo, teaching and the EmulationStation restart are refused while a game runs: with
  `config_save_on_exit` on, RetroArch rewrites a platform's file when the game quits.
- Every save first copies the files it changes to `/var/lib/arcade-panel/backups/<time>/` (the last 20 are kept);
  *Undo last save* restores the newest and removes it.
- Only input settings can be written: keys and values are checked against strict patterns
  (`input_playerN_<button>_btn|axis`, `input_<button|hotkey>_btn|axis`, EmulationStation input names), files keep
  their owner and mode, and are replaced atomically.
- While the page teaches or assigns, the encoders are grabbed (EVIOCGRAB), so presses do not also drive
  EmulationStation. They are released at once when the page leaves those steps, goes to the background or
  closes (`/api/cabinet/release`) and when a game starts; within about 10 s if the page vanishes without
  saying so (closed connection noticed through Caddy); and after 2 minutes without a press (the page then offers
  *Resume*), so a setup page left open never blocks the cabinet.

## How inputs are numbered

RetroArch (udev driver) and EmulationStation (SDL) number buttons and axes from the device's capabilities;
control.py computes both (`input_indices`), following RetroArch 1.19's `udev_joypad.c` and SDL's Linux joystick
code. For the usual arcade encoders both give the same numbers. Hats are `h0up`… in RetroArch and SDL hat masks
(1 up, 2 right, 4 down, 8 left) in EmulationStation.
