#!/usr/bin/env python3
"""
palette-installed-test.py — every Genesi app that draws with Theme.qml loads
the Genesi palette.

Theme.qml pins its surfaces to dark fallbacks unless genesi_palette.install()
has run, but takes the text colour from the system scheme. An app that skips
install() therefore paints system text on Genesi's dark cards: on a light
Plasma theme that is black on near-black. Genesi Find shipped exactly that
(a tester could not see what he typed in the search box).

The check: every Python file that loads QML from a directory whose QML
instantiates `Theme {` must call genesi_palette's install (or resolve(), for an app that
hands the palette to its own QML). Comments are
stripped first, so a comment naming the call does not satisfy it.
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PKGS = os.path.join(HERE, "..", "packages")


def strip_py_comments(src):
    return "\n".join(l.split("#", 1)[0] if not l.lstrip().startswith(('"', "'")) else l
                     for l in src.splitlines())


def strip_qml_comments(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def uses_theme(qml_dir):
    try:
        names = os.listdir(qml_dir)
    except OSError:
        return False
    for fn in names:
        if fn.endswith(".qml") and fn != "Theme.qml":
            with io.open(os.path.join(qml_dir, fn), encoding="utf-8", errors="replace") as fh:
                if re.search(r"(^|\s)Theme\s*\{", strip_qml_comments(fh.read())):
                    return True
    return False


fails, checked = [], 0
for root, _dirs, files in os.walk(PKGS):
    if "__pycache__" in root or os.sep + "src" + os.sep in root + os.sep:
        continue
    for fn in files:
        if not fn.endswith(".py"):
            continue
        path = os.path.join(root, fn)
        with io.open(path, encoding="utf-8", errors="replace") as fh:
            src = strip_py_comments(fh.read())
        if "QQmlApplicationEngine" not in src or ".load(" not in src:
            continue
        if not uses_theme(root):
            continue
        checked += 1
        # install() for apps that draw with Theme.qml; resolve() for the ones
        # that hand the palette to their own QML (the AI island).
        if not re.search(r"genesi_palette\b.*\binstall\b|\binstall\s*\(\s*app|_install_palette\s*\(|install_palette\s*\("
                         r"|from genesi_palette import resolve", src, re.S):
            fails.append(os.path.relpath(path, PKGS))

print("== palette installed ==")
print("  %d app(s) draw with Theme.qml" % checked)
if not checked:
    print("  FAIL  found no app to check -- the scan is broken")
    sys.exit(1)
for f in fails:
    print("  FAIL  %s loads Theme.qml without genesi_palette.install()" % f)
if fails:
    print("\n  Theme.qml's surfaces stay on dark fallbacks without it while its text")
    print("  follows the system: black on near-black under a light theme.")
    sys.exit(1)
print("  PASS  every one installs the Genesi palette")
print("\npalette installed: OK")
