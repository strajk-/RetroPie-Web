"""The Batocera side of arcade_platform.INTERFACE (see arcade_platform.py for what each name means and returns).

Only a facade, apart from the pages' texts at the end: every other name comes from one of the capability modules
next to it, so each can be written and tested on its own. The installer copies this folder next to control.py
(BASE/app), where arcade_platform finds it.
  bat_system    paths, hints, addresses, the stream server, update jobs, power, QR codes, sound
  bat_games     what runs, starting, switching and quitting games, restarting EmulationStation
  bat_outside   starting the games EmulationStation's API cannot start (listed straight under a group)
  bat_library   the game lists and box art, from EmulationStation's HTTP API (es_api)
  bat_input     the cabinet controls: EmulationStation's input config, the per-platform RetroArch binds
  bat_display   capturing the screen
  es_pad        the web pad in EmulationStation's menus
  game_pad      the web pad in games: the extra player's network pad, players' own controllers in other emulators"""
import bat_library as library                                      # noqa: F401
from bat_display import FFMPEG, after_volume_change, audio_argv, display_owned, screen_input  # noqa: F401
from bat_games import (display_owner, es_pid, game_command, game_info, game_running, is_retroarch,  # noqa: F401
                       launch_game, panel_system, restart_es)
from bat_input import (COMBOS_UNAVAILABLE, CONFIG_ROOT, ES_INPUT_WRITE, ensure_game_hooks, es_configs,  # noqa: F401
                       is_virtual, joypad_driver, joystick_order, profiles, reload_es_input, reload_restarts_es,
                       render_es_input, render_profiles, render_systems, system_cfg, systems, takeover_plan,
                       takeover_route, takeover_unroute)
from bat_system import (ARCADE_USER, DEVICES_FILE, HINTS, LIBRARY_PY, LOGIN_FILE, RECOVER_CMD,  # noqa: F401
                        SETTINGS_FILE, STATE_DIR, home, ipv4_addresses,
                        job_running, power_now, power_via_frontend, qr_svg, release_problem,
                        restart_stream_server, start_job)
from es_pad import (MENUS, MENUS_DEFAULT, OTHER, buttons_switched, es_ok_input, menu_ok_button,  # noqa: F401
                    menu_pad)
from game_pad import game_input                                    # noqa: F401

NAME = "batocera"
# what the Games page says before a game starts: on Batocera EmulationStation stays, the game starts over it
LAUNCH_NOTE = "The game starts on the arcade. When you quit it, you are back in EmulationStation."
# the pages' texts that describe RetroPie (arcade_platform: page_texts). In Batocera's game lists (seen on a test VM,
# with its own help line on the TV): the button that chooses launches (held: the game's options), the other of A and
# B goes back, X opens the game's save states (held: favourite), Y searches (held: a random game), SELECT the list's
# options, START the main menu, L / R a page up / down. Which of A and B chooses follows Batocera's "Switch confirm &
# cancel buttons" (es_pad.es_ok_input; X and Y stay, also seen with the switch on) for the arcade's own controllers,
# and each browser's choice for the web pad (es_pad.MENUS). The launch hook is the panel's game script in Batocera's
# scripts folder (bat_input.GAME_HOOK; the reason names its path)
ES_HINT = "%s launch · %s back · X save states · Y search · START menu · SELECT options · L / R page"
HOOKS_ERROR = ("Saved, but the combinations cannot work yet: the panel's game script could not be put in place "
               "({error}).")


def page_texts():
    """Worked out at each request: the switch can change while the panel runs (es_pad.buttons_switched)."""
    switched = buttons_switched()
    es = es_ok_input(switched)
    does = {es: "launch", OTHER[es]: "back"}
    ok = {menus: menu_ok_button(switched, menus) for menus in MENUS}
    hints = {menus: ES_HINT % (pad.upper(), OTHER[pad].upper()) for menus, pad in ok.items()}
    return {
        # the main page's line under its EmulationStation menus pad: the web pad's buttons, for each choice of the
        # Controls page's "Menu buttons" (es_pad.MENUS), and for the default one
        "esHints": hints,
        "esHint": hints[MENUS_DEFAULT],
        # the web pad's button that chooses in the menus for each of those choices ("a" or "b"; the Controls page)
        "menuOk": ok,
        # the cabinet page's EmulationStation functions: the arcade's own controls in the menus
        "esButtons": {"a": does["a"], "b": does["b"], "x": "save states", "y": "search"},
        "hooksError": HOOKS_ERROR,
        # the System page's question before Restart or Shut down while a game runs: Batocera closes it properly first
        "powerGame": "The game that is running is closed the normal way first, so its own saves are kept.",
    }
