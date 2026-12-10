"""Static sanity checks for every Genesi QML file, aimed at the errors that only
surface when QQmlApplicationEngine actually loads the UI — i.e. the ones a build
on a machine without Plasma/Kirigami cannot catch.

Primary check: ATTACHED-TYPE QUALIFICATION. In QML an attached property must be
written with the same qualifier as its module import. With

    import QtQuick.Controls as QQC2

a bare `ScrollBar.vertical:` is not a warning — it is a hard
"Non-existent attached object" load error that takes the whole app down. With a
plain `import QtQuick.Controls` the bare form is the correct one. This shipped
once (genesi-ai-mode pkgrel 135, AdvisorPage.qml) and blanked the Monitor.

Also checks brace/paren/bracket balance (which catches a truncated edit).
"""

import re
import sys
from pathlib import Path

PACKAGES = Path(__file__).resolve().parents[1] / "packages"

# Attached types provided by each module. Only types that are REALLY attachable
# belong here — listing a plain type would cause false positives.
ATTACHED_TYPES = {
    "QtQuick.Controls": {"ScrollBar", "ScrollIndicator", "ToolTip", "SplitView",
                         "StackView", "SwipeView", "Overlay"},
    "QtQuick.Layouts": {"Layout"},
    "QtQuick.Templates": {"ScrollBar", "ScrollIndicator", "ToolTip", "SplitView",
                          "StackView", "SwipeView", "Overlay"},
}

IMPORT = re.compile(r"^\s*import\s+([\w.]+)(?:\s+[\d.]+)?(?:\s+as\s+(\w+))?\s*$",
                    re.M)


def strip(src):
    """Blank out comments and string literals, preserving line numbers.

    This has to be a single pass. Doing it with separate regexes in sequence is
    wrong in both orders: strip comments first and the `//` inside a string like
    "https://x" eats the rest of the line (including its closing brace), strip
    strings first and a quote inside a comment desynchronises the scanner.
    """
    out = []
    i, n = 0, len(src)
    # Last significant character emitted, to tell a REGEX LITERAL from division.
    # `replace(/^file:\/\//, "")` would otherwise be read as a line comment at
    # the escaped slashes and swallow the rest of the line (and its brackets).
    prev = ""
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt not in ("/", "*") and prev in "(,=:[!&|?{;+-*%~^<>":
            out.append(" ")
            i += 1
            while i < n and src[i] != "\n":
                if src[i] == "\\":
                    out.append("  ")
                    i += 2
                    continue
                done = src[i] == "/"
                out.append(" ")
                i += 1
                if done:
                    break
            prev = "/"
            continue
        if c == "/" and nxt == "/":
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
        elif c == "/" and nxt == "*":
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            out.append("  ")
            i = min(i + 2, n)
        elif c in "\"'`":
            quote = c
            out.append(" ")
            i += 1
            while i < n:
                if src[i] == "\\":
                    out.append("  ")
                    i += 2
                    continue
                if src[i] == quote:
                    out.append(" ")
                    i += 1
                    break
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
        else:
            out.append(c)
            if not c.isspace():
                prev = c
            i += 1
    return "".join(out)


# Built-in properties per root type. Deliberately small: a component whose root
# is not listed here is skipped entirely rather than half-checked.
ITEM_PROPS = {
    "id", "objectName", "parent", "data", "children", "resources", "states",
    "transitions", "transform", "anchors", "x", "y", "z", "width", "height",
    "implicitWidth", "implicitHeight", "visible", "opacity", "enabled", "clip",
    "scale", "rotation", "transformOrigin", "smooth", "antialiasing", "focus",
    "activeFocus", "state", "layer", "baselineOffset", "containmentMask",
    "childrenRect", "rotation",
}
ROOT_PROPS = {
    "Item": ITEM_PROPS,
    "Rectangle": ITEM_PROPS | {"color", "radius", "border", "gradient"},
    "MouseArea": ITEM_PROPS | {"hoverEnabled", "acceptedButtons", "cursorShape",
                               "propagateComposedEvents", "preventStealing",
                               "containsMouse", "pressed", "drag", "scrollGestureEnabled"},
}

_API_CACHE = {}


def component_api(comp_path):
    """Property/handler names a local component legitimately accepts, or None
    when its root type is not one we model."""
    key = str(comp_path)
    if key in _API_CACHE:
        return _API_CACHE[key]
    src = strip(comp_path.read_text(encoding="utf-8", errors="replace"))
    # Root type = first `TypeName {` after the import block.
    root = re.search(r"^\s*([A-Z]\w*(?:\.[A-Z]\w*)?)\s*\{", src, re.M)
    base = ROOT_PROPS.get(root.group(1)) if root else None
    if base is None:
        _API_CACHE[key] = None
        return None
    names = set(base)
    for m in re.finditer(r"\bproperty\s+(?:alias\s+|[\w.<>]+\s+)(\w+)", src):
        names.add(m.group(1))
    for m in re.finditer(r"\bsignal\s+(\w+)", src):
        names.add("on" + m.group(1)[0].upper() + m.group(1)[1:])
    # Any `onFoo` handler is allowed: signals can come from the base type too.
    _API_CACHE[key] = names
    return names


def block_body(code, brace_index):
    """Text between a `{` and its matching `}`, or None if unbalanced."""
    depth = 0
    for i in range(brace_index, len(code)):
        if code[i] == "{":
            depth += 1
        elif code[i] == "}":
            depth -= 1
            if depth == 0:
                return code[brace_index + 1:i]
    return None


def direct_bindings(body):
    """`name:` bindings at the block's OWN level — never inside a nested block,
    which would belong to a child element, and never dotted (attached
    properties like Layout.fillWidth are resolved by a different mechanism).

    Names DECLARED in the block are excluded. `property string icon: ""` is a
    declaration whose default value happens to look exactly like a binding, and
    a component extending another (StatTile's root is FCard) legitimately adds
    its own properties that way."""
    declared = {m.group(1) for m in
                re.finditer(r"\bproperty\s+(?:alias\s+|[\w.<>]+\s+)(\w+)", body)}
    declared |= {m.group(1) for m in re.finditer(r"\bsignal\s+(\w+)", body)}
    # `component Hand: Item { ... }` declares an inline component; the name
    # before the colon is not a binding.
    declared |= {m.group(1) for m in
                 re.finditer(r"\bcomponent\s+(\w+)\s*:", body)}

    out, depth = [], 0
    for m in re.finditer(r"[{}()\[\]]|(?<![\w.])([A-Za-z_]\w*)\s*:(?!:)", body):
        tok = m.group(0)
        if tok in "{([":
            depth += 1
        elif tok in "})]":
            depth -= 1
        elif depth == 0 and m.group(1):
            name = m.group(1)
            if not name.startswith("on") and name not in declared:
                out.append((name, m.start(1)))
    return out


failures = []
checked = 0

for path in sorted(PACKAGES.rglob("*.qml")):
    raw = path.read_text(encoding="utf-8", errors="replace")
    code = strip(raw)
    rel = path.relative_to(PACKAGES)
    checked += 1

    # Quickshell looks for `pragma Singleton` only in the file's header, and
    # the header ends at the first line containing "{" -- a comment's
    # included. Past that, the file loads as a plain type: no instance, and
    # every call on it "is not a function" (GenesiWallpaperState, pkgrel 59).
    raw_lines = raw.splitlines()
    for n, text in enumerate(raw_lines):
        if text.strip() == "pragma Singleton":
            early = [i for i in range(n) if "{" in raw_lines[i]]
            if early:
                failures.append(
                    f"{rel}:{early[0] + 1}: a '{{' above `pragma Singleton` "
                    f"(line {n + 1}) ends Quickshell's header scan -- the "
                    f"file would load as a plain type, not a singleton")
            break

    # How is each module imported here: qualified (as X) or plain?
    qualifier = {}
    for module, alias in IMPORT.findall(raw):
        qualifier[module] = alias or ""

    # An attached type must carry its module's qualifier — no more, no less.
    for module, types in ATTACHED_TYPES.items():
        if module not in qualifier:
            continue
        alias = qualifier[module]
        for typ in types:
            # A bare `Type.property:` binding at the start of a line.
            for m in re.finditer(rf"^[ \t]*({typ})\.\w+\s*:", code, re.M):
                line = code[:m.start()].count("\n") + 1
                if alias:
                    failures.append(
                        f"{rel}:{line}: `{typ}....` is unqualified but {module} is "
                        f"imported as `{alias}` -> write `{alias}.{typ}....` "
                        f"(would fail at load with 'Non-existent attached object')")
            if alias:
                continue
            # Inverse: qualified use of a module imported plainly.
            for m in re.finditer(rf"^[ \t]*(\w+)\.({typ})\.\w+\s*:", code, re.M):
                if m.group(1) in qualifier.values():
                    line = code[:m.start()].count("\n") + 1
                    failures.append(
                        f"{rel}:{line}: `{m.group(1)}.{typ}....` is qualified but "
                        f"{module} is imported plainly -> write `{typ}....`")

    # ── A property named like a signal handler ──────────────────────────────
    # `property color onAccent: ...` does not reliably declare a property. QML
    # reads a name that is `on` followed by a capital as a signal handler, and
    # what happens next depends on the value -- both outcomes verified under
    # Qt 6.11:
    #
    #   a literal     -> LOAD ERROR, "Cannot assign a value to a signal
    #                    (expecting a script to be run)", which takes the whole
    #                    file down. In a singleton of design tokens that is
    #                    every component importing it.
    #   an expression -> loads, the property exists, and the binding is
    #                    SILENTLY DROPPED. The property keeps its default: an
    #                    invalid colour, which paints black.
    #
    # The second is why this check exists. genesi-ui-kit's GButton carried
    # `readonly property color onAccent` computing a contrast colour, and every
    # filled button had been drawing its label in flat black instead -- nobody
    # noticed, because black is what that expression returns on a light accent.
    for m in re.finditer(r"^[ \t]*(?:readonly\s+)?property\s+\w+\s+"
                         r"(on[A-Z]\w*)\s*:", code, re.M):
        line = code[:m.start()].count("\n") + 1
        failures.append(
            f"{rel}:{line}: `{m.group(1)}` is parsed as a handler for a signal "
            f"called `{m.group(1)[2].lower() + m.group(1)[3:]}`, not as a "
            f"property -> rename it (would fail at load with 'Cannot assign a "
            f"value to a signal')")

    # ── Unknown property assigned to a LOCAL component ──────────────────────
    # QML resolves properties at LOAD time, so `FIcon { theme: ... }` on a
    # component that has no `theme` is not a warning — it aborts the whole
    # component tree with "Cannot assign to non-existent property", and the app
    # does not open at all. That is exactly how a broken Genesi Forge shipped
    # (SecretsPanel passed `theme` to FIcon, which only has name/color/size).
    #
    # Only components defined in the SAME directory are checked, and only when
    # their root type is one whose built-in properties we actually know. Anything
    # else is skipped rather than guessed at — a false positive here would block
    # CI on correct code, which is worse than the bug it catches.
    siblings = {p.stem: p for p in path.parent.glob("*.qml")}
    for comp_name, comp_path in siblings.items():
        if comp_name == path.stem:
            continue
        known = component_api(comp_path)
        if known is None:
            continue                      # unknown root type: do not guess
        for m in re.finditer(rf"\b{comp_name}\s*{{", code):
            body = block_body(code, m.end() - 1)
            if body is None:
                continue
            for prop, offset in direct_bindings(body):
                if prop in known:
                    continue
                line = code[:m.end() + offset].count("\n") + 1
                failures.append(
                    f"{rel}:{line}: `{comp_name}` has no property `{prop}` "
                    f"(would abort at load with 'Cannot assign to non-existent "
                    f"property \"{prop}\"' and the app would not open)")

    for op, cl, label in (("{", "}", "braces"), ("(", ")", "parens"),
                          ("[", "]", "brackets")):
        delta = code.count(op) - code.count(cl)
        if delta:
            failures.append(f"{rel}: unbalanced {label} (delta={delta})")

    # NOTE: deliberately NOT checking id uniqueness per file. QML ids only have
    # to be unique within a COMPONENT scope, so two delegates may legitimately
    # both use `id: lbl` (genesi-netinspect does), and a JS object literal like
    # `{ id: id, name: … }` is not an id declaration at all (AutomationCanvas
    # does). Getting that right needs a real parser; a naive rule only cries wolf.

# ── Every QML file the Monitor uses must be INSTALLED ───────────────────────
#
# A .qml that exists in the source tree but is missing from the PKGBUILD loads
# fine here and is "Type unavailable" on the user's machine, which blanks the
# page that referenced it. That is exactly how pkgrel 135 shipped a Monitor
# with no Automations tab, and it is invisible to every other check because the
# file itself is perfectly valid.
_mon = PACKAGES / "genesi-ai-mode" / "monitor"
_pkgbuild = (PACKAGES / "genesi-ai-mode" / "PKGBUILD").read_text(encoding="utf-8")
for _f in sorted(_mon.glob("*.qml")):
    if _f.stem not in _pkgbuild:
        failures.append("%s is not installed by the PKGBUILD" % _f.name)

# ── The Automations family's theme must define what that family uses ───────
#
# Those files get a CanvasTheme (a self-contained graphite palette, no
# dependency on the shared Theme.qml) passed in as `theme`. `violet` was
# referenced by two of them and defined only in the SHARED theme, so the icons
# were handed `undefined` as a colour and drew nothing -- invisible on a dark
# background, and the only trace was a QML warning nobody sees without running
# the app.
_CANVAS_FAMILY = ["AutomationsPage.qml", "AutomationCanvas.qml",
                  "AutomationConfigPanel.qml", "CanvasNode.qml", "PaletteItem.qml"]
_mondir = PACKAGES / "genesi-ai-mode" / "monitor"
_ct = (_mondir / "CanvasTheme.qml").read_text(encoding="utf-8")
_defined = set(re.findall(r"property\s+\w+\s+(\w+)\s*:", _ct))
_defined |= set(re.findall(r"function\s+(\w+)\s*\(", _ct))
for _name in _CANVAS_FAMILY:
    _f = _mondir / _name
    if not _f.exists():
        continue
    _used = set(re.findall(r"theme\.(\w+)", _f.read_text(encoding="utf-8")))
    for _miss in sorted(_used - _defined):
        failures.append("%s uses theme.%s, which CanvasTheme.qml does not define"
                        % (_name, _miss))

# ── `theme: theme` binds a property to ITSELF ──────────────────────────────
#
# QML resolves a bare name on the right-hand side against the object's OWN
# properties before the enclosing scope's ids. So in
#
#     GButton { theme: theme; accent: theme.green }
#
# the component is handed `undefined`, and the sibling binding reading
# theme.green throws. It is invisible without running the app — the only trace
# is a QML warning — and it shipped in genesi-snapshots (every Restore and
# Delete button in the list unstyled), genesi-ports, genesi-sandboxes and the
# Monitor's AdvisorPage. Qualify it (`theme: root.theme`) or name the id
# something the property cannot shadow (`appTheme`).
_SELF_BIND = re.compile(r"(?<![.\w])theme:\s*theme(?![.\w])")
for _f in sorted(PACKAGES.rglob("*.qml")):
    _txt = _f.read_text(encoding="utf-8", errors="replace")
    for _n, _line in enumerate(_txt.splitlines(), 1):
        if _line.lstrip().startswith("//"):
            continue
        if _SELF_BIND.search(_line):
            # The path, not just the basename: five of these files are called
            # Main.qml, and "Main.qml:228" tells you nothing about which app.
            failures.append("%s:%d writes `theme: theme`, which binds the "
                            "property to itself"
                            % (_f.relative_to(PACKAGES).as_posix(), _n))

# ── A StyledSlider that is read like a QtQuick Slider writes nothing ───────
#
# caelestia's StyledSlider extends QtQuick.Templates.Slider but does not use
# it: a MouseArea of its own drives `pos`, a 0-to-1 position, and hands that
# position back through `interaction`. The template's `value` and `pressed`
# are never touched by a drag.
#
# So a row written the obvious way --
#
#     value: someConfigValue
#     onPressedChanged: if (!pressed) write(value)
#
# loads clean, animates its handle, snaps back on release and writes nothing.
# A handler for a property that never changes is not an error anywhere. That
# shipped, and it was every slider in the shell studio at once.
#
# The check runs on the COMMENT-STRIPPED source, because the paragraph above
# this one names both of the strings it is looking for, and three Genesi
# guards have already passed on the bug they existed to catch by matching
# their own prose.
_SLIDER = re.compile(r"\bStyledSlider\s*\{")
for _f in sorted(PACKAGES.rglob("*.qml")):
    _code = strip(_f.read_text(encoding="utf-8", errors="replace"))
    _rel = _f.relative_to(PACKAGES).as_posix()
    for _m in _SLIDER.finditer(_code):
        _body = block_body(_code, _m.end() - 1)
        if _body is None:
            continue
        _line = _code[:_m.start()].count(chr(10)) + 1
        if "onPressedChanged" in _body:
            failures.append("%s:%d a StyledSlider watching `pressed` -- the "
                            "template's pressed stays false, the custom "
                            "MouseArea is what handles the drag"
                            % (_rel, _line))
        if "onInteraction" not in _body:
            failures.append("%s:%d a StyledSlider with no `onInteraction` -- "
                            "nothing else tells you the handle moved"
                            % (_rel, _line))

# ── a method whose name starts upper-case ───────────────────────────────────
#
# "Method names cannot begin with an upper case letter" is a LOAD error: the
# whole component refuses to compile. The Monitor's Image page shipped a
# `function L(o)` helper for exactly one review; only an offscreen load caught
# it. Comments and strings are stripped first, so prose cannot trip it.
_UPPER_FN = re.compile(r"(?<![.\w])function\s+([A-Z]\w*)\s*\(")
for _f in sorted(PACKAGES.rglob("*.qml")):
    _code = strip(_f.read_text(encoding="utf-8", errors="replace"))
    for _m in _UPPER_FN.finditer(_code):
        failures.append("%s:%d `function %s` -- QML refuses a method name that "
                        "starts upper-case (load error)"
                        % (_f.relative_to(PACKAGES).as_posix(),
                           _code[:_m.start()].count(chr(10)) + 1, _m.group(1)))

# ── Kirigami types KDE Frameworks 6 removed ─────────────────────────────────
#
# "Kirigami.BasicListItem is not a type" is a LOAD error that blanks the whole
# page: the Genesi Update KCM shipped it and showed only an error on Plasma 6
# (tester report). KF6 dropped the KF5 list items; ItemDelegate (or
# org.kde.kirigami.delegates) replaces them.
_KF6_GONE = re.compile(r"\b(?:Kirigami|\w+)\.(BasicListItem|AbstractListItem)\b")
for _f in sorted(PACKAGES.rglob("*.qml")):
    _code = strip(_f.read_text(encoding="utf-8", errors="replace"))
    for _m in _KF6_GONE.finditer(_code):
        failures.append("%s:%d Kirigami.%s -- removed in KDE Frameworks 6, the "
                        "page fails to load"
                        % (_f.relative_to(PACKAGES).as_posix(),
                           _code[:_m.start()].count(chr(10)) + 1, _m.group(1)))

print(f"checked {checked} QML files")
if failures:
    print(f"\n{len(failures)} PROBLEM(S):")
    for f in failures:
        print("  FAIL " + f)
else:
    print("ALL CHECKS PASSED")
sys.exit(1 if failures else 0)
