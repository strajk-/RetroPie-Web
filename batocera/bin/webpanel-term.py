#!/usr/bin/env python3
"""A small full-screen terminal for the Web Panel menu (webpanel-menu.py), drawn with pygame, for Batocera images without
xterm. The Raspberry Pi 3's image runs labwc (Wayland) without Xwayland, so it has neither xterm nor an X server;
it has pygame, as every Batocera image does. ports/Web Panel.sh uses xterm where there is one (PC, Pi 4 and 5) and
this terminal otherwise.

It runs the menu in a pseudo-terminal, draws what the menu and dialog write (the xterm control sequences they use:
cursor moves, erasing, scrolling, colours, line drawing) and turns the keys it gets into what xterm would send. The
keys come from a keyboard or from the controllers, through Batocera's evmapy and the menu's own virtual keyboard,
as with xterm. Closing the window (Hotkey + Start: Batocera's hotkeygen sends Alt+F4) ends the menu.

usage: webpanel-term.py COMMAND [ARGUMENT...]"""
import codecs
import errno
import fcntl
import os
import pty
import select
import signal
import struct
import sys
import termios
import time

ROWS = 40                   # text lines on the screen, about what xterm -fs 16 shows on a 1080-line screen
FONTS = ("/usr/share/fonts/dejavu", "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/TTF")
FG, BG = (255, 255, 255), (0, 0, 0)          # xterm -fg white -bg black
PALETTE = [(0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0), (0, 0, 238), (205, 0, 205), (0, 205, 205),
           (229, 229, 229), (127, 127, 127), (255, 0, 0), (0, 255, 0), (255, 255, 0), (92, 92, 255), (255, 0, 255),
           (0, 255, 255), (255, 255, 255)]                                  # xterm's 16 colours
BOLD, DIM, UNDERLINE, REVERSE = 1, 2, 4, 8
# the DEC line-drawing set (ESC ( 0), for programs that use it instead of Unicode
DEC = {"j": "\u2518", "k": "\u2510", "l": "\u250c", "m": "\u2514", "n": "\u253c", "q": "\u2500", "t": "\u251c",
       "u": "\u2524", "v": "\u2534", "w": "\u252c", "x": "\u2502", "a": "\u2592", "`": "\u25c6", "f": "\u00b0",
       "g": "\u00b1", "~": "\u00b7", "o": "\u23ba", "s": "\u23bd", "0": "\u2588", "y": "\u2264", "z": "\u2265",
       "{": "\u03c0", "|": "\u2260", "}": "\u00a3", ",": "\u2190", "+": "\u2192", ".": "\u2193", "-": "\u2191",
       "h": "\u2591"}


def colour(c):
    """An xterm colour number (0-255) or (r, g, b) as (r, g, b)."""
    if isinstance(c, tuple):
        return c
    if c < 16:
        return PALETTE[c]
    if c < 232:
        steps = (0, 95, 135, 175, 215, 255)
        c -= 16
        return steps[c // 36], steps[c // 6 % 6], steps[c % 6]
    v = 8 + 10 * (c - 232)
    return v, v, v


class Screen:
    """The text on the screen and what xterm's control sequences do to it. A cell is (character, attributes);
    attributes are (foreground, background, flags), the colours an xterm colour number, (r, g, b) or None for the
    default. Erasing paints the current background, as xterm does (ncurses counts on that)."""

    def __init__(self, cols, rows):
        self.cols, self.rows = cols, rows
        self.replies = []                    # answers to the program's questions (cursor position...)
        self.reset()

    def reset(self):
        self.attr = (None, None, 0)
        self.grid = [self.blank_line() for _ in range(self.rows)]
        self.x = self.y = 0
        self.top, self.bottom = 0, self.rows - 1
        self.saved = (0, 0, self.attr)
        self.wrap_next = False
        self.charsets, self.shift = ["B", "B"], 0
        self.app_keys, self.cursor, self.autowrap = False, True, True
        self.state, self.buf, self.last = "text", "", " "
        self.dirty = set(range(self.rows))

    def blank(self):
        return " ", (self.attr[0], self.attr[1], 0)

    def blank_line(self):
        return [self.blank()] * self.cols

    # -------------------------------------------------------------------------------------------- parsing
    def feed(self, text):
        for ch in text:
            state = self.state
            if state == "text":
                if ch == "\x1b":
                    self.state = "esc"
                elif ch < " " or ch == "\x7f":
                    self.control(ch)
                else:
                    self.put(ch)
            elif state == "esc":
                self.state, self.buf = "text", ""
                if ch == "[":
                    self.state = "csi"
                elif ch == "]" or ch in "P_^X":
                    self.state = "string"        # OSC (window title...), DCS...: skipped up to BEL or ESC \
                elif ch in "()*+":
                    self.state, self.buf = "charset", ch
                elif ch in "#% ":
                    self.state = "skip"
                else:
                    self.esc(ch)
            elif state == "csi":
                if "@" <= ch <= "~":
                    self.state = "text"
                    self.csi(self.buf, ch)
                elif ch == "\x1b":
                    self.state = "esc"
                elif len(self.buf) < 64:
                    self.buf += ch
            elif state == "string":
                if ch == "\x07":
                    self.state = "text"
                elif ch == "\x1b":
                    self.state = "string-esc"
            elif state == "string-esc":
                self.state = "text" if ch == "\\" else "string"
            elif state == "charset":
                if self.buf in "()":
                    self.charsets[0 if self.buf == "(" else 1] = ch
                self.state = "text"
            else:                                # "skip": one character after ESC # / ESC % / ESC space
                self.state = "text"

    def control(self, ch):
        if ch == "\r":
            self.x, self.wrap_next = 0, False
        elif ch in "\n\x0b\x0c":
            self.linefeed()
        elif ch == "\x08":
            self.x, self.wrap_next = max(0, self.x - 1), False
        elif ch == "\t":
            self.x = min(self.cols - 1, (self.x // 8 + 1) * 8)
        elif ch == "\x0e":
            self.shift = 1
        elif ch == "\x0f":
            self.shift = 0

    def put(self, ch):
        if self.charsets[self.shift] == "0":
            ch = DEC.get(ch, ch)
        if self.wrap_next:
            self.wrap_next = False
            if self.autowrap:
                self.x = 0
                self.linefeed()
        self.grid[self.y][self.x] = (ch, self.attr)
        self.dirty.add(self.y)
        self.last = ch
        if self.x == self.cols - 1:
            self.wrap_next = True
        else:
            self.x += 1

    def linefeed(self):
        self.wrap_next = False
        if self.y == self.bottom:
            self.scroll(1)
        elif self.y < self.rows - 1:
            self.y += 1

    def scroll(self, n, top=None):
        """Moves the lines from `top` (default: the scroll region's) to its bottom up by n (down if n < 0)."""
        top = self.top if top is None else top
        if not top <= self.bottom:
            return
        n = max(-(self.bottom - top + 1), min(self.bottom - top + 1, n))
        for _ in range(abs(n)):
            if n > 0:
                del self.grid[top]
                self.grid.insert(self.bottom, self.blank_line())
            else:
                del self.grid[self.bottom]
                self.grid.insert(top, self.blank_line())
        self.dirty.update(range(top, self.bottom + 1))

    def esc(self, ch):
        if ch == "7":
            self.saved = (self.x, self.y, self.attr)
        elif ch == "8":
            self.x, self.y, self.attr = self.saved
            self.wrap_next = False
        elif ch == "D":
            self.linefeed()
        elif ch == "E":
            self.x = 0
            self.linefeed()
        elif ch == "M":
            if self.y == self.top:
                self.scroll(-1)
            elif self.y > 0:
                self.y -= 1
        elif ch == "c":
            self.reset()

    def erase(self, y, x0, x1):
        line = self.grid[y]
        for x in range(max(0, x0), min(self.cols, x1)):
            line[x] = self.blank()
        self.dirty.add(y)

    def csi(self, params, final):
        private = params[:1] if params[:1] in ("?", ">", "<", "=", "!") else ""
        nums = []
        for p in params[len(private):].replace(":", ";").split(";"):
            nums.append(int(p) if p.isdigit() else 0)

        def n(i=0, default=1):
            v = nums[i] if i < len(nums) else 0
            return v or default
        if private == "?":
            if final in "hl":
                for p in nums:
                    self.mode(p, final == "h")
            return
        if private:
            return
        rows, cols = self.rows, self.cols
        if final in "Hf":
            self.y, self.x = min(rows - 1, n(0) - 1), min(cols - 1, n(1) - 1)
        elif final == "A":
            self.y = max(0, self.y - n())
        elif final in "Be":
            self.y = min(rows - 1, self.y + n())
        elif final in "Ca":
            self.x = min(cols - 1, self.x + n())
        elif final == "D":
            self.x = max(0, self.x - n())
        elif final == "E":
            self.x, self.y = 0, min(rows - 1, self.y + n())
        elif final == "F":
            self.x, self.y = 0, max(0, self.y - n())
        elif final in "G`":
            self.x = min(cols - 1, n() - 1)
        elif final == "d":
            self.y = min(rows - 1, n() - 1)
        elif final == "J":
            mode = n(0, 0)
            if mode == 0:
                self.erase(self.y, self.x, cols)
                for y in range(self.y + 1, rows):
                    self.erase(y, 0, cols)
            elif mode == 1:
                self.erase(self.y, 0, self.x + 1)
                for y in range(self.y):
                    self.erase(y, 0, cols)
            else:
                for y in range(rows):
                    self.erase(y, 0, cols)
        elif final == "K":
            mode = n(0, 0)
            self.erase(self.y, *((self.x, cols) if mode == 0 else (0, self.x + 1) if mode == 1 else (0, cols)))
        elif final == "X":
            self.erase(self.y, self.x, self.x + n())
        elif final == "@":
            line, k = self.grid[self.y], min(n(), cols - self.x)
            line[self.x:] = [self.blank()] * k + line[self.x:cols - k]
            self.dirty.add(self.y)
        elif final == "P":
            line, k = self.grid[self.y], min(n(), cols - self.x)
            line[self.x:] = line[self.x + k:] + [self.blank()] * k
            self.dirty.add(self.y)
        elif final in "LM":
            if self.top <= self.y <= self.bottom:
                self.scroll(-n() if final == "L" else n(), top=self.y)
                self.x = 0
        elif final == "S":
            self.scroll(n())
        elif final == "T":
            self.scroll(-n())
        elif final == "b":
            for _ in range(min(n(), rows * cols)):
                self.put(self.last)
            return
        elif final == "r":
            top, bottom = n(0) - 1, min(rows, n(1, rows)) - 1
            if top < bottom:
                self.top, self.bottom = top, bottom
                self.x = self.y = 0
        elif final == "m":
            self.sgr(nums or [0])
        elif final == "s":
            self.saved = (self.x, self.y, self.attr)
        elif final == "u":
            self.x, self.y, self.attr = self.saved
        elif final == "n" and n(0, 0) == 6:
            self.replies.append("\x1b[%d;%dR" % (self.y + 1, self.x + 1))
        elif final == "n" and n(0, 0) == 5:
            self.replies.append("\x1b[0n")
        elif final == "c" and n(0, 0) == 0:
            self.replies.append("\x1b[?1;2c")
        self.wrap_next = False

    def mode(self, p, on):
        if p == 1:
            self.app_keys = on
        elif p == 7:
            self.autowrap = on
        elif p == 25:
            self.cursor = on
        elif p in (47, 1047, 1049):           # the other screen: one is enough here, so start clean
            if p == 1049 and on:
                self.saved = (self.x, self.y, self.attr)
            for y in range(self.rows):
                self.erase(y, 0, self.cols)
            if p == 1049 and not on:
                self.x, self.y, self.attr = self.saved

    def sgr(self, nums):
        fg, bg, flags = self.attr
        i = 0
        while i < len(nums):
            p = nums[i]
            if p == 0:
                fg, bg, flags = None, None, 0
            elif p in (1, 2, 4, 7):
                flags |= {1: BOLD, 2: DIM, 4: UNDERLINE, 7: REVERSE}[p]
            elif p == 22:
                flags &= ~(BOLD | DIM)
            elif p == 24:
                flags &= ~UNDERLINE
            elif p == 27:
                flags &= ~REVERSE
            elif 30 <= p <= 37:
                fg = p - 30
            elif 40 <= p <= 47:
                bg = p - 40
            elif 90 <= p <= 97:
                fg = p - 90 + 8
            elif 100 <= p <= 107:
                bg = p - 100 + 8
            elif p == 39:
                fg = None
            elif p == 49:
                bg = None
            elif p in (38, 48) and i + 1 < len(nums):
                if nums[i + 1] == 5 and i + 2 < len(nums):
                    c, i = nums[i + 2] % 256, i + 2
                elif nums[i + 1] == 2 and i + 4 < len(nums):
                    c, i = tuple(v % 256 for v in nums[i + 2:i + 5]), i + 4
                else:
                    c = None
                if p == 38:
                    fg = c
                else:
                    bg = c
            i += 1
        self.attr = (fg, bg, flags)


# ------------------------------------------------------------------------------------------------ drawing and keys
def find_font(name):
    for folder in FONTS:
        path = os.path.join(folder, name)
        if os.path.exists(path):
            return path
    return None


class View:
    def __init__(self, pygame, surface):
        self.pg, self.surface = pygame, surface
        w, h = surface.get_size()
        regular, bold = find_font("DejaVuSansMono.ttf"), find_font("DejaVuSansMono-Bold.ttf")
        size = max(8, h // ROWS)
        while True:                            # the biggest font whose lines fit ROWS on the screen
            self.font = pygame.font.Font(regular, size)
            if self.font.get_linesize() <= h // ROWS or size <= 8:
                break
            size -= 1
        self.bold = pygame.font.Font(bold, size) if bold else self.font
        self.cw, self.ch = self.font.size("M")[0], self.font.get_linesize()
        self.cols, self.rows = max(20, w // self.cw), max(5, h // self.ch)
        self.cursor_at = None

    def colours(self, attr):
        fg, bg, flags = attr
        if flags & BOLD and isinstance(fg, int) and fg < 8:
            fg += 8                            # (xterm shows bold colours bright)
        fgc, bgc = FG if fg is None else colour(fg), BG if bg is None else colour(bg)
        if flags & REVERSE:
            fgc, bgc = bgc, fgc
        if flags & DIM:
            fgc = tuple(v // 2 for v in fgc)
        return fgc, bgc

    def draw(self, scr):
        cursor = (scr.x, scr.y) if scr.cursor else None
        if cursor != self.cursor_at:
            for c in (self.cursor_at, cursor):
                if c and c[1] < scr.rows:
                    scr.dirty.add(c[1])
            self.cursor_at = cursor
        if not scr.dirty:
            return False
        for y in sorted(scr.dirty):
            line, x = scr.grid[y], 0
            while x < scr.cols:                # runs of cells alike; the cursor's cell is a run of its own
                attr, start = line[x][1], x
                if cursor == (x, y):
                    x += 1
                else:
                    while x < scr.cols and line[x][1] == attr and cursor != (x, y):
                        x += 1
                fgc, bgc = self.colours(attr)
                if cursor == (start, y):
                    fgc, bgc = bgc, fgc
                rect = (start * self.cw, y * self.ch, (x - start) * self.cw, self.ch)
                self.surface.fill(bgc, rect)
                text = "".join(c for c, _ in line[start:x])
                if text.strip():
                    font = self.bold if attr[2] & BOLD else self.font
                    self.surface.blit(font.render(text, True, fgc), rect[:2])
                if attr[2] & UNDERLINE:
                    self.surface.fill(fgc, (rect[0], rect[1] + self.ch - 2, rect[2], 1))
        scr.dirty.clear()
        return True


def keys_for(pygame, ev, app_keys):
    """What xterm sends for a key (printable characters come as text input instead)."""
    k = ev.key
    arrows = {pygame.K_UP: "A", pygame.K_DOWN: "B", pygame.K_RIGHT: "C", pygame.K_LEFT: "D", pygame.K_HOME: "H",
              pygame.K_END: "F"}
    if k in arrows:
        return ("\x1bO" if app_keys else "\x1b[") + arrows[k]
    if k == pygame.K_TAB and ev.mod & pygame.KMOD_SHIFT:
        return "\x1b[Z"
    other = {pygame.K_RETURN: "\r", pygame.K_KP_ENTER: "\r", pygame.K_ESCAPE: "\x1b", pygame.K_TAB: "\t",
             pygame.K_BACKSPACE: "\x7f", pygame.K_PAGEUP: "\x1b[5~", pygame.K_PAGEDOWN: "\x1b[6~",
             pygame.K_INSERT: "\x1b[2~", pygame.K_DELETE: "\x1b[3~", pygame.K_F1: "\x1bOP", pygame.K_F2: "\x1bOQ",
             pygame.K_F3: "\x1bOR", pygame.K_F4: "\x1bOS"}
    if k in other:
        return other[k]
    if ev.mod & pygame.KMOD_CTRL and pygame.K_a <= k <= pygame.K_z:
        return chr(k - pygame.K_a + 1)
    return ""


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__.split("\n\n")[-1])
    try:
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame
    except ImportError:
        sys.exit("webpanel-term.py: pygame is missing")
    try:
        pygame.display.init()
        surface = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
    except pygame.error as e:
        sys.exit("webpanel-term.py: no screen to show the menu on (%s)" % e)
    pygame.font.init()
    pygame.display.set_caption("Web Panel")
    pygame.mouse.set_visible(False)
    pygame.key.set_repeat(400, 40)
    view = View(pygame, surface)
    surface.fill(BG)
    pygame.display.flip()
    scr = Screen(view.cols, view.rows)

    pid, fd = pty.fork()
    if pid == 0:                               # the menu, on the pseudo-terminal
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", view.rows, view.cols, 0, 0))
            os.environ.update(TERM="xterm", NCURSES_NO_UTF8_ACS="1")
            os.execvp(sys.argv[1], sys.argv[1:])
        finally:
            os._exit(127)
    decode = codecs.getincrementaldecoder("utf-8")(errors="replace").decode
    try:
        pygame.key.start_text_input()
    except AttributeError:
        pass
    running = True
    while running:
        out = []
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                running = False
            elif ev.type == pygame.KEYDOWN:
                out.append(keys_for(pygame, ev, scr.app_keys))
            elif ev.type == pygame.TEXTINPUT:
                out.append(ev.text)
        out += scr.replies
        del scr.replies[:]
        if out and running:
            try:
                os.write(fd, "".join(out).encode())
            except OSError:
                running = False
        try:
            ready = select.select([fd], [], [], 0.02)[0]
            while ready and running:
                data = os.read(fd, 65536)
                if not data:
                    running = False
                    break
                scr.feed(decode(data))
                ready = select.select([fd], [], [], 0)[0]
        except OSError as e:                   # EIO: the menu has ended
            if e.errno not in (errno.EIO, errno.EBADF):
                raise
            running = False
        if view.draw(scr):
            pygame.display.flip()
    # the window closed (Hotkey + Start) or the menu ended: end the menu and dialog, if they still run
    try:
        os.killpg(pid, signal.SIGHUP)
    except OSError:
        pass
    for _ in range(20):
        if os.waitpid(pid, os.WNOHANG)[0]:
            break
        time.sleep(0.05)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except OSError:
            pass
    pygame.quit()


if __name__ == "__main__":
    main()
