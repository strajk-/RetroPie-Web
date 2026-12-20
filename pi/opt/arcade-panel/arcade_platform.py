"""Which machine the panel runs on, and that platform's side of everything the panel does differently there.

    import arcade_platform as P

NAME is chosen once, here: $ARCADE_PLATFORM when set ("retropie" or "batocera", for tests and unusual setups),
else "batocera" when /usr/share/batocera/batocera.version exists, else "retropie". Every name in INTERFACE then
comes from one of two complete implementations: platform_retropie.py (next to this file) or batocera_platform.py
(copied next to it by the Batocera installer, from batocera/app/ in the project). A RetroPie install has no
Batocera files, so RetroPie never loads Batocera code, and neither side can call the other by accident.
batocera/tools/seam_check.py checks that both define every name below with the same parameters.

Not called platform.py on purpose: control.py puts its own folder first on sys.path, and that name would hide
Python's own `platform` module (aiohttp imports it). Standard library only; works with Python 3.7 (RetroPie 4.8).

The interface, by group. "async" marks coroutines. control.py calls these on its event loop, which also carries
the controllers' input, so they must answer at once (from memory, /proc or a small file): home, game_info,
panel_system, es_pid, is_retroarch, joypad_driver, audio_argv, display_owned, menu_pad, page_texts, and
library.systems, system, rom_path and thumb_file. Everything else runs in a worker thread (it may wait a few seconds).

system
  NAME                     "retropie" or "batocera"
  ARCADE_USER              the user that runs EmulationStation and owns its sound session
  STATE_DIR, LOGIN_FILE, DEVICES_FILE, SETTINGS_FILE
                           defaults for $STATE_DIRECTORY, $ARCADE_LOGIN_FILE, $ARCADE_DEVICES_FILE and
                           $ARCADE_SETTINGS_FILE (the callers keep os.environ.get(VAR, P.X))
  LIBRARY_PY               the game library's helper script (its `worker` and `warm` commands)
  HINTS                    {"log": where the panel's log is, "passwd": the command that adds an administrator}
  home()                   the EmulationStation user's home folder (the game library's `home` argument)
  async ipv4_addresses()   frozenset of the machine's IPv4 addresses, or None when they cannot be read
  async restart_stream_server()      (rc, error text): restart the stream server (MediaMTX)
  job_running(name)        True while the job `name` (an update) runs
  start_job(name, folder, command, description, env, log, result)
                           run the shell command in folder as a job that outlives the panel, with env (a dict)
                           added; its output goes to the file log, its exit code to the file result. Raises
                           RuntimeError(text) when it cannot start
  RECOVER_CMD              the command (a list) that puts the previous version back
  release_problem(names, top)        why an update ZIP (its file names, its top folder) cannot be installed
                           here, or None
  power_via_frontend(action, es_pid) "reboot" or "poweroff" through the frontend, as its own menu would; False
                           when it was not done (then power_now follows)
  async power_now(action)  (rc, error text): reboot or power off straight away
  async qr_svg(url)        a QR code of url as SVG bytes, or None

games
  game_running()           True while a game runs
  game_info()              {"system", "emulator", "rom"} of the running game (the platform's own ids), Nones
                           when unknown
  panel_system(sid)        the system id as the pages know it (their controller drawings), or None
  display_owner()          the program that owns the screen ("emulationstatio" for EmulationStation, as /proc
                           comm cuts it), "" for nobody, None when that cannot be read
  es_pid()                 EmulationStation's process id, or None
  launch_game              None: control.py's own launch (RetroPie's console typing); else
                           async launch_game(path) -> error text or None, the frontend starting that ROM
  game_command(name)       a RetroArch network command's name (QUIT, SAVE_STATE, ...) for emulators that do not
                           read them; called after control.py sent the network command. True when it did something
  restart_es(pid)          restart EmulationStation; error text or None
  is_retroarch(emulator, core)       True when the emulator a launch hook names is RetroArch
  LAUNCH_NOTE              None (the Games page's own sentence about starting a game), or this system's sentence

library
  library                  the game library module: systems(home), system(home, sid), games(home, sid,
                           build=True), rom_path(s, rid), art_source(home, s, game) -> picture path or None,
                           thumb_file(thumb_dir, src, width), make_thumb(src, out, width), art_shapes(), DISK,
                           HIDDEN_SYSTEMS, and the command line `worker STATE_DIR` / `warm HOME STATE_DIR WIDTH
                           [SKIP...]` (see library.py)

controllers
  menu_pad()               None: control.py's uinput Pad; else an object with Pad's interface (clients, ui,
                           connect(), disconnect(), button(name, down), axis(name, v), release_all(), suppress(on)).
                           With takes_menus True it also takes each browser's choice of menu buttons (a press's
                           "menus", as the page sent it): button(name, down, menus), and does(name, menus), what
                           that button does in the menus, for the Controls page's probe ("does" in its answer)
  es_configs()             {deviceName: {"guid", "inputs": {name: {"type", "id", "value"[, "code"]}}[, "source"]}}
  ES_INPUT_WRITE           the EmulationStation input config the cabinet page writes
  render_es_input(es_ch)   that file's new content (bytes) with es_ch = {deviceName: {input: {type, id, value}
                           or None}}
  profiles()               {deviceName: {"file", "binds"}}: RetroArch's per-controller defaults
  render_profiles(prof_ch, profs)    {path: new content} of the profile files that change
  systems()                [{"id", "name", "roms", "binds", "ports"}]: platforms with their own binds
  system_cfg(sid)          the RetroArch-format file of a platform's binds (exists once this returns)
  CONFIG_ROOT              the folder every file the cabinet page writes is under (backups are checked against it)
  joypad_driver()          RetroArch's joypad driver ("udev", ...)
  joystick_order(found)    joysticks() in RetroArch's player order
  is_virtual(syspath, phys)          True for a joystick that is no real controller (uinput)
  render_systems(sys_ch)   {path: new content} for {platform: {key: value}}: the files of the platforms' own binds
  reload_es_input          None: EmulationStation reads its controller config only when it starts (RetroPie); else
                           a function that makes it use the saved file now (blocks; error text or None)
  reload_restarts_es()     True when that (or the restart button) restarts EmulationStation
  COMBOS_UNAVAILABLE       None, or why button combinations cannot be used here (the page shows it)
  ensure_game_hooks()      put the launch hooks in place that tell the panel when a game starts and ends
  takeover_plan(opened)    a game with button combinations is about to start and control.py is about to make a copy
                           of every real joystick: opened = [{"info": its joysticks() entry, "dev": the real one
                           (evdev, open)}]. Returns what takeover_route will change, as a dict that goes into the
                           panel's takeover.json before it does (so a crash can be undone), or None when the game
                           cannot be pointed at copies now
  takeover_route(state, opened)      point the game at the copies (each entry of opened now has "ui", its copy:
                           uinput) instead of the real joysticks, and grab the real ones (control.py passes their
                           presses on to the copies)
  takeover_unroute(state)  undo takeover_route from that note (also after a crash; state may be None)

sound and picture
  audio_argv(cmd)          the argv that runs cmd (a list) in the sound server's session
  after_volume_change(volume, muted) after the panel changed the speakers (either may be None)
  FFMPEG                   the ffmpeg the panel runs for the MJPEG view
  display_owned()          True while someone owns the screen, so it can be captured safely
  async screen_input(fps)  (ffmpeg input arguments, video filter prefix, env or None) to capture the screen

the web pad in games
  game_input()             called (on the event loop) as a game starts. None: players 1 and 2 drive RetroArch's network
                           pads and every other press goes to the menu pad, which is then an extra controller in the
                           game (RetroPie). Else an object for that game: settle() looks at the game (a worker thread;
                           control.py calls it every second until `settled` is True, and sets `settled` itself when it
                           raises); after each call control.py routes by `netpad`, False when the game reads no network
                           pad, and `extra`, the network pad the extra player drives (or None).
                           takes(player) is True when that player's presses go to button(player, name, down),
                           axis(player, name, value) and stick(player, s, x, y) instead; knows(player, kind, what) for
                           the Controls page's probe; release_all(); close() when the game ends or the panel stops

pages
  page_texts()             None (the pages keep their own texts), or {name: text} for the texts that differ on this
                           system, as they are at this moment (a frontend setting can change them): "esHint" (the line
                           under the main page's EmulationStation menus pad), "esHints" (that line for each choice of
                           menu buttons a browser can make: {choice: line}), "menuOk" ({choice: the web pad's button
                           that chooses in the menus}; it also makes the Controls page offer the choice), "esButtons"
                           ({ES function: what it does}, the cabinet page's EmulationStation functions), "hooksError"
                           (the cabinet page's message when the launch hooks could not be added; "{error}" in it is
                           replaced by the reason), "powerGame" (the System page's question before Restart or Shut
                           down while a game runs). The pages ask for them in /auth/status and /api/cabinet"""
import os
import sys

BATOCERA_VERSION = "/usr/share/batocera/batocera.version"

INTERFACE = (
    # system
    "NAME", "ARCADE_USER", "STATE_DIR", "LOGIN_FILE", "DEVICES_FILE", "SETTINGS_FILE", "LIBRARY_PY", "HINTS",
    "home", "ipv4_addresses", "restart_stream_server", "job_running", "start_job", "RECOVER_CMD", "release_problem",
    "power_via_frontend", "power_now", "qr_svg",
    # games
    "game_running", "game_info", "panel_system", "display_owner", "es_pid", "launch_game", "game_command",
    "restart_es", "is_retroarch", "LAUNCH_NOTE",
    # library
    "library",
    # controllers
    "menu_pad", "es_configs", "ES_INPUT_WRITE", "render_es_input", "profiles", "render_profiles", "systems",
    "render_systems", "reload_es_input", "reload_restarts_es",
    "system_cfg", "CONFIG_ROOT", "joypad_driver", "joystick_order", "is_virtual", "COMBOS_UNAVAILABLE",
    "ensure_game_hooks", "takeover_plan", "takeover_route", "takeover_unroute",
    # sound and picture
    "audio_argv", "after_volume_change", "FFMPEG", "display_owned", "screen_input",
    # the web pad in games
    "game_input",
    # pages
    "page_texts",
)
PLATFORMS = ("retropie", "batocera")
# the modules of the Batocera side (batocera/app/): when one is missing, the install is incomplete
BATOCERA_MODULES = ("batocera_platform", "bat_system", "bat_games", "bat_library", "bat_input", "bat_display",
                    "es_pad", "es_api",
                    "bat_outside", "game_pad")


def _detect():
    name = os.environ.get("ARCADE_PLATFORM", "").strip().lower()
    if name:
        if name not in PLATFORMS:
            raise ImportError("ARCADE_PLATFORM=%r: the panel knows only %s" % (name, " and ".join(PLATFORMS)))
        return name
    return "batocera" if os.path.exists(BATOCERA_VERSION) else "retropie"


NAME = _detect()
if NAME == "batocera":
    try:
        import batocera_platform as _impl
    except ModuleNotFoundError as e:
        if e.name not in BATOCERA_MODULES:
            raise
        raise ImportError("the panel's Batocera files are missing (%s.py, next to %s): install with "
                          "batocera/install.sh" % (e.name, os.path.dirname(os.path.abspath(__file__)))) from None
else:
    import platform_retropie as _impl

_missing = [n for n in INTERFACE if not hasattr(_impl, n)]
if _missing:
    raise ImportError("%s lacks %s" % (_impl.__name__, ", ".join(_missing)))
if _impl.NAME != NAME:
    raise ImportError("%s is the %s side, not %s" % (_impl.__name__, _impl.NAME, NAME))
_here = sys.modules[__name__]
for _n in INTERFACE:
    setattr(_here, _n, getattr(_impl, _n))
del _here, _n, _missing
