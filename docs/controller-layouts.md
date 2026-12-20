# Per-platform controller layouts

For developers: how the panel's drawn controllers work, and how to add one for another platform. Which keys and
buttons play them is in the README, under [Keyboards and gamepads](../README.md#keyboards-and-gamepads).

The panel draws the controller of whatever is running. The drawings live in
`pi/opt/arcade-panel/www/platforms.js` (styles in `platforms.css`), shared with the cabinet controls page.

---

## How the page knows what is running

1. RetroPie's launcher (`runcommand`) writes `/dev/shm/runcommand.info` when a game starts: line 1 is the
   system, line 2 the emulator, line 3 the ROM path.
2. `control.py` polls for a `retroarch` process every second. When a game starts or stops, it reads that file and
   sends a state message to every open page over the WebSocket:

   ```
   {"t":"state","game":true,"system":"gb","emulator":"lr-gambatte","rom":"Tetris (World)",...}
   ```

   On the Pi, this shows the same fields:

   ```
   curl 127.0.0.1:8890/status
   ```
3. The page calls `setLayout(state)`. The system name goes through `LAYOUT_FOR` to pick a drawing:
   - no game: `es`, the EmulationStation navigation pad. On Batocera the arcade sends its own hint lines for it in
     `/auth/status`: `texts.esHints` has one line for each *Menu buttons* choice on the Controls page, and
     `texts.esHint` the default one;
   - a system in `LAYOUT_FOR`: that platform's drawing;
   - any other system: the `es` drawing with the hint "Standard RetroArch pad".

---

## What each drawn button sends

Every drawn button carries the RetroPad button it presses (`data-b`), so the label on screen can follow the real
console while the emulator gets what it expects. The mappings below come from each emulator's source.

| Layout | Emulator | Drawn button → RetroPad |
|---|---|---|
| gb, gbc | gambatte | A→A, B→B (1:1) |
| gba | mGBA | A, B, L, R 1:1 |
| nes | FCEUmm | A, B 1:1 |
| snes | Snes9x | A, B, X, Y, L, R 1:1 |
| megadrive | Genesis Plus GX | A→Y, B→B, C→A, X→L, Y→X, Z→R, MODE→Select |
| mastersystem | Genesis Plus GX | 1→B, 2→A, PAUSE→Start |
| neogeo | FBNeo (classic) | A→B, B→A, C→Y, D→X |
| gamegear, sg-1000 | Genesis Plus GX | 1→B, 2→A, Start (SG-1000: Pause)→Start |
| segacd | Genesis Plus GX | as megadrive |
| sega32x | PicoDrive | as megadrive (X, Y, Z, Mode need the core's "6 button pad" option) |
| fds | Nestopia | A, B 1:1, X / Y = turbo A / B, L = insert / flip disk, R = swap disk |
| psx | PCSX ReARMed (DualShock) | Cross→B, Circle→A, Square→Y, Triangle→X, L1/R1→L/R, L2/R2, L3/R3, Select, Start, both sticks; ANALOG = L1 + R1 + Select |
| n64 | Mupen64Plus-Next | A→B, B→Y, Z→L2, L/R→L/R, Start; C buttons on the right stick (or R2 + A/Y/B/X) |
| pcengine | Beetle PCE Fast | I→A, II→B, Select, Run→Start |
| ngp, ngpc | Beetle NeoPop | A→B, B→A, Option→Start |
| atarilynx | Handy | A, B 1:1, Option 1/2→L/R, Pause→Start |
| atari2600 | Stella 2014 | Fire→B, Select, Reset→Start, difficulty A→L/R (B→L2/R2) |
| atari7800 | ProSystem | button 1→B, button 2→A, Reset→X, Select, Pause→Start, difficulty→L/R |
| atari800 | atari800 | Fire→B, START/SELECT/OPTION→Start/Select/L, Return→X, Space→Y |
| atari5200 | atari800 | top fire→B, bottom fire→A, Start, Pause→Select, keypad # * 0 1 2 3 7→Y X L R L2 R2 L3 |
| arcade, fba | FinalBurn Neo (Classic) | Button 1-6→B, A, Y, X, R, L; Coin→Select |
| mame-libretro | MAME 2003 | Button 1-6→B, Y, X, A, L, R; Coin→Select |
| coleco | FinalBurn Neo | fire→B / A; keypad 1-6→L R L2 R2 L3 R3, *→Select, #→Start (7 8 9 0 on the right stick) |
| msx | FinalBurn Neo | button 1→B, 2→A |
| channelf | FinalBurn Neo | push→B, pull→X, twist left/right→Y/A; console 1-4→R, L, Select, Start |
| vectrex | vecx | button 1-4→A, B, X, Y |
| zxspectrum | Fuse | fire→A (also X, Y), B = Up, Enter→L, Space→R (needs a joystick type chosen in RetroArch) |
| amstradcpc | Caprice32 | fire 1-3→A, B, X; Space→Y, Control→L, Enter→R; Select = combo key |

The cabinet controls page (setup.html) reads each console's button names from these drawings, so a new drawing
also gives its platform proper names there.

The D-pad (or the Neo Geo stick) sends axis messages (`data-a`, `data-v`), like the real pad's stick.

Analog sticks (`data-s`: 0 left, 1 right; the PlayStation's two and the N64's one) are dragged with a finger or
the mouse. They send `{t: 'stick', s, x, y, p}` with -32767..32767 per axis, as a gamepad's sticks do, and the
centre when let go. A finger cannot press a drawn stick in, so L3 and R3 are small buttons under the sticks.
Sticks only reach games: in the menus control.py drops them.

A drawn button can stand for several RetroPad buttons at once (`PAD_MULTI` in platforms.js). The only one is the
DualShock's ANALOG, which holds L1 + R1 + Select: PCSX ReARMed's default combination for switching between digital
and analog mode. The cabinet controls page and the Controls page do not assign it; it follows the three.

### The PlayStation's DualShock

PCSX ReARMed gives games the digital pad unless RetroArch chooses another controller type, and games made for
the DualShock (Ape Escape) then say no analog controller is plugged in. The installer sets the DualShock for
players 1 and 2 through `control.py --psx-dualshock`: `input_libretro_device_p1/p2 = "517"` in the core's remap
file, `configs/psx/PCSX-ReARMed/PCSX-ReARMed.rmp` (under the system's `input_remapping_directory`). RetroArch
reads the controller type only from remap files; in `retroarch.cfg` it is ignored. A type already set is left
alone. Like the real one the DualShock starts in digital mode, so games play as with the old pad; games that need
the sticks switch it to analog themselves, and ANALOG switches it by hand.

---

## Keyboard and controllers

Inputs come from the drawn buttons, the keyboard and every controller the browser sees. Controllers go through
the Gamepad API, which current Firefox and Chrome also offer over plain HTTP.

Under *Controls*, each device can be switched on or off, given a player (or follow the panel's P1/P2/Extra
choice) and have its buttons set: click a button on the drawing of the current console's pad, or in the list,
then press the key or controller button. The settings live in the browser (`localStorage` key
`arcade.controls`); nothing is stored on the Pi.

- Mappings are per RetroPad button, so one mapping works on every console. The drawing only shows which physical
  button that is on the console being played.
- The defaults are `KB_DEFAULT` and `PAD_DEFAULT` in `index.html`, listed in the README. Controller buttons go by
  position, as in RetroArch. Each drawn button shows its key as a small keycap, following the mapping.
- A RetroPad button counts as held while any device holds it. Each message carries the device's player (`p`), so
  one browser can drive player 1 from the keyboard and player 2 from a controller.

---

## Adding a platform

1. Add an entry to `LAYOUTS`. `vb` is the SVG viewBox size (keep the width at 300 so it fits the sidebar),
   `hint` is the line shown under the pad, and `draw()` returns SVG made from the helpers:
   - `rb(b, cx, cy, r, fill, label, o)`: round button;
   - `pb(b, cx, cy, w, h, rot, fill, caption, o)`: pill (Select/Start), optionally slanted;
   - `sb(b, x, y, w, h, fill, label, o)`: shoulder button;
   - `cross(cx, cy, size, fill)`: D-pad;
   - `stick(cx, cy, R, r0, ball)`: arcade stick;
   - `astick(s, cx, cy, R, kr, o)`: analog stick a finger drags (`s` 0 left, 1 right), with its L3 / R3 button
     under it unless `o.press` is false.

   Options `o`: `k` places the keycap (`n`, `s`, `e`, `w`, `ne`), plus `title`, `ink`, `rim`, `cap`, `capInk`.
2. Map the RetroPie system name(s) to it in `LAYOUT_FOR`, and give a display name in `SYSTEM_NAMES`.
3. Look up how the emulator maps RetroPad buttons to the console's buttons, then set each drawn button's `b` to
   the RetroPad button, not the console's label.
4. Check it locally (see the README) at a 1280×720 window: the whole sidebar must fit without scrolling.
5. Check how the phone page cuts it into pieces (`pad.html`, ⋯ > *Arrange the controls*):
   - all directions become one piece;
   - Select and Start become one piece where no other control sits between them;
   - shoulder buttons (`sb`) stay apart from the other buttons;
   - other buttons less than 20 units apart join;
   - a loose `<text>` label goes with the control nearest to it (within 24 units). Give decoration such as a
     console's name the class `logo` so it stays out of the pieces.
