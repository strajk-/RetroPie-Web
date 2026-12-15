# Per-platform controller layouts

The panel draws the controller of whatever is running. All of it lives in
`pi/opt/arcade-panel/www/index.html`, in the block that starts at `const KEY_FOR`.

## How the page knows what is running

1. RetroPie's launcher (`runcommand`) writes `/dev/shm/runcommand.info` when a game starts:
   line 1 system, line 2 emulator, line 3 ROM path.
2. `control.py` polls for a `retroarch` process every second. When a game starts or stops it reads that
   file and sends `{"t":"state","game":true,"system":"gb","emulator":"lr-gambatte","rom":"Tetris (World)",...}`
   to every open page over the WebSocket. `curl 127.0.0.1:8890/status` on the Pi shows the same fields.
3. The page calls `setLayout(state)`. The system name goes through `LAYOUT_FOR` to pick a drawing:
   - no game: `es`, the EmulationStation navigation pad;
   - a system in `LAYOUT_FOR`: that platform's drawing;
   - any other system: the `es` drawing with the hint "Standard RetroArch pad".

## What each drawn button sends

Every drawn button carries the RetroPad button it presses (`data-b`), so the label on screen can follow
the real console while the emulator gets what it expects. The mappings below come from each emulator's source.

| Layout | Emulator | Drawn button → RetroPad |
|---|---|---|
| gb, gbc | gambatte | A→A, B→B (1:1) |
| gba | mGBA | A, B, L, R 1:1 |
| nes | FCEUmm | A, B 1:1 |
| snes | Snes9x | A, B, X, Y, L, R 1:1 |
| megadrive | Genesis Plus GX | A→Y, B→B, C→A, X→L, Y→X, Z→R, MODE→Select |
| mastersystem | Genesis Plus GX | 1→B, 2→A, PAUSE→Start |
| neogeo | FBNeo (classic) | A→B, B→A, C→Y, D→X |

The D-pad (or the Neo Geo stick) sends axis messages (`data-a`, `data-v`), like the real pad's stick.

## Keyboard

The keys are the same on every layout (`KEY_FOR`): arrows = D-pad, X = RetroPad A, Z = B, S = X, A = Y,
Q = L, W = R, Enter = Start, Shift = Select. Each drawn button shows its key as a small keycap. A key whose
RetroPad button the current console does not have does nothing.

## Adding a platform

1. Add an entry to `LAYOUTS`: `vb` is the SVG viewBox size (keep the width at 300 so it fits the sidebar),
   `hint` is the line shown under the pad, `draw()` returns SVG made from the helpers:
   - `rb(b, cx, cy, r, fill, label, o)` round button;
   - `pb(b, cx, cy, w, h, rot, fill, caption, o)` pill (Select/Start), optionally slanted;
   - `sb(b, x, y, w, h, fill, label, o)` shoulder button;
   - `cross(cx, cy, size, fill)` D-pad; `stick(cx, cy, R, r0, ball)` arcade stick.
   Options `o`: `k` places the keycap (`n`, `s`, `e`, `w`, `ne`), plus `title`, `ink`, `rim`, `cap`, `capInk`.
2. Map the RetroPie system name(s) to it in `LAYOUT_FOR`, and give a display name in `SYSTEM_NAMES`.
3. Look up how the emulator maps RetroPad buttons to the console's buttons, then set each drawn button's
   `b` to the RetroPad button, not the console's label.
4. Check it locally (see the README) at a 1280×720 window: the whole sidebar must fit without scrolling.

Layouts exist for gb, gbc, gba, nes (and fds), snes, megadrive (and genesis, segacd, sega32x),
mastersystem (and gamegear, sg1000) and neogeo. Arcade systems such as `arcade` and `mame-libretro`
use the standard pad.
