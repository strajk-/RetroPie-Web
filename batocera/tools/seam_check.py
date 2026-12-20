#!/usr/bin/env python3
"""Checks the platform seam (pi/opt/arcade-panel/arcade_platform.py):
  - platform_retropie.py and batocera_platform.py both define every name in arcade_platform.INTERFACE, functions
    with the same parameters (and both async, or neither), and the library module the functions the panel uses;
  - the shared files (everything RetroPie runs: pi/opt/arcade-panel, the menu, arcade-panel-passwd) parse as
    Python 3.7 (RetroPie 4.8 / Buster), have no annotations Python 3.7 would evaluate, and use no standard-library
    names newer than 3.7 (those are warnings: a few have fallbacks).
It reads the sources only, so it runs anywhere (Windows too). --import also imports both sides and compares
inspect.signature (Linux, with the panel's packages; ARCADE_PLATFORM is not needed for that).

usage: seam_check.py [--shared DIR] [--batocera DIR] [--import]
       (defaults: the repository's pi/opt/arcade-panel and batocera/app; on a box with everything in one folder,
       give that folder for both)"""
import ast
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
# what control.py uses of P.library (and the helper's command line, checked separately)
LIBRARY_NAMES = ("systems", "system", "games", "rom_path", "art_source", "thumb_file", "make_thumb", "art_shapes",
                 "DISK", "HIDDEN_SYSTEMS")
MAY_BE_NONE = ("launch_game", "COMBOS_UNAVAILABLE", "reload_es_input")      # None on one side, something on the other
# standard-library names newer than Python 3.7 -> the version that added them
NEWER_THAN_37 = {
    "indent": "3.9 (xml.etree.ElementTree.indent)", "removeprefix": "3.9", "removesuffix": "3.9",
    "to_thread": "3.9 (asyncio.to_thread)", "cached_property": "3.8", "TaskGroup": "3.11", "bit_count": "3.10",
    "pairwise": "3.10", "batched": "3.12", "is_relative_to": "3.9", "waitstatus_to_exitcode": "3.9",
    "pidfd_open": "3.9", "prod": "3.8 (math.prod)", "isqrt": "3.8", "lcm": "3.9", "BooleanOptionalAction": "3.9",
    "Literal": "3.8", "TypedDict": "3.8", "Protocol": "3.8", "Final": "3.8",
    "zoneinfo": "3.9", "tomllib": "3.11", "graphlib": "3.9",
}
NEWER_MODULES = {"zoneinfo", "tomllib", "graphlib"}
BATOCERA_LATER = {}     # arcade_platform.BATOCERA_LATER (read from its source): names the facade does not import yet
NEWER_ATTRS = set(NEWER_THAN_37) - NEWER_MODULES

problems, warnings = [], []


def parse(path, feature_version=None):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    # feature_version came with Python 3.8; an older Python parses with its own grammar anyway
    kw = {"feature_version": feature_version} if feature_version and sys.version_info >= (3, 8) else {}
    return ast.parse(src, filename=path, **kw), src


def params(fn):
    """A function's parameters as comparable text: name, kind and whether it has a default."""
    a = fn.args
    out = []
    pos = list(getattr(a, "posonlyargs", [])) + list(a.args)
    first_default = len(pos) - len(a.defaults)
    for i, arg in enumerate(pos):
        out.append(arg.arg + ("=" if i >= first_default else ""))
    if a.vararg:
        out.append("*" + a.vararg.arg)
    elif a.kwonlyargs:
        out.append("*")
    for arg, d in zip(a.kwonlyargs, a.kw_defaults):
        out.append(arg.arg + ("=" if d is not None else ""))
    if a.kwarg:
        out.append("**" + a.kwarg.arg)
    return "(" + ", ".join(out) + ")"


class Module:
    """What a module defines at its top level, from its source; `from X import y` is followed into X."""
    cache = {}

    def __init__(self, name, dirs):
        self.name, self.dirs, self.path = name, dirs, None
        for d in dirs:
            p = os.path.join(d, name + ".py")
            if os.path.isfile(p):
                self.path = p
                break
        self.defs, self.src = {}, ""
        if self.path:
            tree, self.src = parse(self.path)
            for node in tree.body:
                self._take(node)

    @classmethod
    def get(cls, name, dirs):
        key = (name, tuple(dirs))
        if key not in cls.cache:
            cls.cache[key] = Module(name, dirs)
        return cls.cache[key]

    def _take(self, node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.defs[node.name] = ("async def" if isinstance(node, ast.AsyncFunctionDef) else "def", params(node))
        elif isinstance(node, ast.ClassDef):
            self.defs[node.name] = ("class", None)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            for t in targets:
                names = [t] if isinstance(t, ast.Name) else (t.elts if isinstance(t, ast.Tuple) else [])
                for n in names:
                    if isinstance(n, ast.Name):
                        none = isinstance(value, (ast.Constant, getattr(ast, "NameConstant", ast.Constant))) \
                            and value.value is None
                        self.defs[n.id] = ("None", None) if none else ("value", None)
        elif isinstance(node, ast.Import):
            for a in node.names:
                self.defs[a.asname or a.name.split(".")[0]] = ("module", a.name)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            for a in node.names:
                self.defs[a.asname or a.name] = ("from", (node.module, a.name))
        elif isinstance(node, ast.Try):
            for n in node.body:
                self._take(n)
        elif isinstance(node, ast.If):
            for n in node.body + node.orelse:
                self._take(n)

    def resolve(self, name, depth=0):
        """(kind, detail, where) of a name, following imports; None if it is not there."""
        d = self.defs.get(name)
        if d is None:
            return None
        kind, detail = d
        if kind == "from" and depth < 5:
            mod, attr = detail
            src = Module.get(mod, self.dirs)
            if src.path is None:
                return ("missing module", mod, self.name)
            got = src.resolve(attr, depth + 1)
            return got if got else ("missing", "%s.%s" % (mod, attr), self.name)
        return (kind, detail, self.name)


def describe(r):
    kind, detail, where = r
    return "%s%s (%s)" % (kind, detail if kind.endswith("def") else "", where)


def compare(name, a, b, label_a, label_b):
    if a is None or b is None:
        for r, label in ((a, label_a), (b, label_b)):
            if r is None:
                problems.append("%s: missing in %s" % (name, label))
        return
    for r, label in ((a, label_a), (b, label_b)):
        if r[0].startswith("missing"):
            problems.append("%s: %s imports it from %s, which %s" % (name, label, r[1],
                            "does not exist" if r[0] == "missing module" else "does not define it"))
            return
    ka, kb = a[0], b[0]
    if ka.endswith("def") and kb.endswith("def"):
        if ka != kb:
            problems.append("%s: %s in %s, %s in %s" % (name, ka, label_a, kb, label_b))
        elif a[1] != b[1]:
            problems.append("%s: parameters %s in %s, %s in %s" % (name, a[1], label_a, b[1], label_b))
        return
    if name in MAY_BE_NONE and "None" in (ka, kb):
        other = kb if ka == "None" else ka
        if name == "launch_game" and other not in ("None", "async def"):
            problems.append("launch_game: must be None or an async function, is %s" % other)
        return
    if ka.endswith("def") != kb.endswith("def") or (ka == "module") != (kb == "module"):
        problems.append("%s: %s in %s, %s in %s" % (name, describe(a), label_a, describe(b), label_b))


def check_seam(shared, bato):
    tree, _ = parse(os.path.join(shared, "arcade_platform.py"))
    interface = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "INTERFACE" for t in node.targets):
            interface = ast.literal_eval(node.value)
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "BATOCERA_LATER" for t in node.targets):
            BATOCERA_LATER.update(ast.literal_eval(node.value))
    if not interface:
        problems.append("arcade_platform.py: no INTERFACE tuple found")
        return []
    dirs = [shared, bato]
    rp = Module.get("platform_retropie", dirs)
    bp = Module.get("batocera_platform", [bato, shared])
    for m, label in ((rp, "platform_retropie.py"), (bp, "batocera_platform.py")):
        if m.path is None:
            problems.append("%s not found (looked in %s)" % (label, ", ".join(m.dirs)))
    if rp.path is None or bp.path is None:
        return interface
    for name in interface:
        b = bp.resolve(name)
        if b is None and name in BATOCERA_LATER:         # arcade_platform takes it from that module meanwhile
            b = Module.get(BATOCERA_LATER[name], [bato, shared]).resolve(name)
            warnings.append("%s: batocera_platform.py does not import it yet (arcade_platform takes it from %s.py)"
                            % (name, BATOCERA_LATER[name]))
        compare(name, rp.resolve(name), b, "platform_retropie", "batocera_platform")
    # the library modules: the functions control.py calls, and the helper's command line
    libs = []
    for m, label in ((rp, "platform_retropie"), (bp, "batocera_platform")):
        r = m.resolve("library")
        if r and r[0] == "module":
            libs.append((Module.get(r[1], [bato, shared] if m is bp else dirs), label))
    if len(libs) == 2:
        (la, na), (lb, nb) = libs
        for name in LIBRARY_NAMES:
            compare("library." + name, la.resolve(name), lb.resolve(name), la.name, lb.name)
        for lib in (la, lb):
            if not re.search(r'__name__\s*==\s*"__main__"', lib.src) or '"worker"' not in lib.src or '"warm"' not in lib.src:
                problems.append("%s.py: no `worker` / `warm` command line" % lib.name)
    return interface


def annotations_in(tree):
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            for arg in list(getattr(a, "posonlyargs", [])) + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
                if arg is not None and arg.annotation is not None:
                    out.append((arg.lineno, "annotation on %s" % arg.arg))
            if node.returns is not None:
                out.append((node.lineno, "return annotation of %s" % node.name))
        elif isinstance(node, ast.AnnAssign):
            out.append((node.lineno, "annotated assignment"))
    return out


def shared_files(shared):
    files = []
    for root, dirs, names in os.walk(shared):
        dirs[:] = [d for d in dirs if d not in ("www", "__pycache__")]
        for n in sorted(names):
            p = os.path.join(root, n)
            if n.endswith(".py"):
                files.append(p)
            elif "." not in n:
                try:
                    with open(p, encoding="utf-8") as f:
                        if "python" in f.readline():
                            files.append(p)
                except (OSError, UnicodeDecodeError):
                    pass
    passwd = os.path.join(REPO, "pi", "usr", "local", "bin", "arcade-panel-passwd")
    if os.path.isfile(passwd) and os.path.normpath(shared) == os.path.join(REPO, "pi", "opt", "arcade-panel"):
        files.append(passwd)
    return files


def check_py37(files):
    for p in files:
        rel = os.path.relpath(p, REPO) if p.startswith(REPO) else p
        try:
            tree, src = parse(p, (3, 7))
        except SyntaxError as e:
            problems.append("%s:%s: not Python 3.7: %s" % (rel, e.lineno, e.msg))
            continue
        future = "from __future__ import annotations" in src
        if not future:
            for line, what in annotations_in(tree):
                problems.append("%s:%d: %s (evaluated when defined in Python 3.7)" % (rel, line, what))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in NEWER_ATTRS:
                warnings.append("%s:%d: .%s is Python %s" % (rel, node.lineno, node.attr, NEWER_THAN_37[node.attr]))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for m in mods:
                    if m.split(".")[0] in NEWER_MODULES:
                        warnings.append("%s:%d: module %s is Python %s" % (rel, node.lineno, m, NEWER_THAN_37[m.split(".")[0]]))
                if isinstance(node, ast.ImportFrom):
                    for a in node.names:
                        if a.name in NEWER_ATTRS:
                            warnings.append("%s:%d: %s is Python %s" % (rel, node.lineno, a.name, NEWER_THAN_37[a.name]))


def check_import(shared, bato, interface):
    import inspect
    sys.path[:0] = [shared, bato]
    import platform_retropie as rp
    import batocera_platform as bp
    for name in interface:
        a, b = getattr(rp, name, None), getattr(bp, name, None)
        if b is None and name in BATOCERA_LATER:
            b = getattr(__import__(BATOCERA_LATER[name]), name, None)
        if callable(a) and callable(b) and not inspect.ismodule(a):
            sa, sb = inspect.signature(a), inspect.signature(b)
            if [(p.name, p.kind, p.default is p.empty) for p in sa.parameters.values()] != \
               [(p.name, p.kind, p.default is p.empty) for p in sb.parameters.values()]:
                problems.append("%s: signature %s on RetroPie, %s on Batocera (imported)" % (name, sa, sb))
            if inspect.iscoroutinefunction(a) != inspect.iscoroutinefunction(b):
                problems.append("%s: async on one side only (imported)" % name)
    print("imported both sides: platform_retropie.NAME=%r, batocera_platform.NAME=%r" % (rp.NAME, bp.NAME))


def main():
    args = sys.argv[1:]
    shared = os.path.join(REPO, "pi", "opt", "arcade-panel")
    bato = os.path.join(REPO, "batocera", "app")
    if "--shared" in args:
        shared = os.path.abspath(args[args.index("--shared") + 1])
    if "--batocera" in args:
        bato = os.path.abspath(args[args.index("--batocera") + 1])
    interface = check_seam(shared, bato)
    files = shared_files(shared)
    check_py37(files)
    if "--import" in args and not problems:
        check_import(shared, bato, interface)
    for w in warnings:
        print("warning: " + w)
    for p in problems:
        print("PROBLEM: " + p)
    print("%d interface names, %d shared files checked for Python 3.7: %s" %
          (len(interface), len(files), "%d problem(s)" % len(problems) if problems else "all good"))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
