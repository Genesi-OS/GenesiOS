#!/usr/bin/env python3
"""The live ISO's boot menu must read the same in every boot mode.

profiledef.sh sets bootmodes=('bios.syslinux' 'uefi.grub'), so the entry a
user actually sees comes from one of three files depending on how the
machine booted:

    BIOS    -> archiso/syslinux/archiso_sys-linux.cfg   (MENU LABEL)
    UEFI    -> archiso/grub/grub.cfg                    (menuentry "...")
    Ventoy  -> archiso/grub/loopback.cfg                (menuentry "...")

When those names drift apart, nothing fails to boot -- which is exactly why
it goes unnoticed. What breaks is support: no email, doc or forum post can
name an entry without first asking the user which firmware path they took.
That happened for real (2026-12-24): a user on a BIOS machine was told to
pick the nomodeset entry by its UEFI name and reported it was not in his
menu, because the BIOS file called the same entry something else entirely.

So: every label in the BIOS menu must appear character-identical in both
GRUB menus. The reverse is NOT required -- GRUB legitimately offers extra
entries that the BIOS menu does not carry.

This compares the files against each other and never greps for a literal
entry name, so the check cannot pass by matching its own prose.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ARCHISO = Path(__file__).resolve().parent.parent / "archiso"

SYSLINUX = ARCHISO / "syslinux" / "archiso_sys-linux.cfg"
GRUB_MENUS = (
    ARCHISO / "grub" / "grub.cfg",
    ARCHISO / "grub" / "loopback.cfg",
)

# Spacers and the greeting are decoration, not bootable entries.
DECORATION = re.compile(r"^(Welcome\b|-+$)")

SYSLINUX_LABEL = re.compile(r"^\s*MENU LABEL\s+(.+?)\s*$", re.MULTILINE)
GRUB_LABEL = re.compile(r"^\s*menuentry\s+\"([^\"]+)\"", re.MULTILINE)


def read(path: Path) -> str:
    if not path.is_file():
        sys.exit(f"FAIL: expected boot menu file is missing: {path}")
    return path.read_text(encoding="utf-8")


def labels(path: Path, pattern: re.Pattern[str]) -> list[str]:
    found = pattern.findall(read(path))
    return [name for name in found if not DECORATION.match(name)]


def main() -> int:
    bios = labels(SYSLINUX, SYSLINUX_LABEL)
    if not bios:
        sys.exit(f"FAIL: no menu entries parsed from {SYSLINUX} -- check the format")

    problems: list[str] = []
    for menu in GRUB_MENUS:
        other = set(labels(menu, GRUB_LABEL))
        if not other:
            sys.exit(f"FAIL: no menu entries parsed from {menu} -- check the format")
        for name in bios:
            if name not in other:
                problems.append(
                    f"  {menu.name}: has no entry named {name!r}\n"
                    f"    (the BIOS menu offers it, so a user told to pick it by\n"
                    f"     this name will not find it after booting the other way)"
                )

    if problems:
        print("FAIL: boot menu entry names differ between boot modes.\n")
        print("\n".join(problems))
        print(
            "\nRename so the BIOS entry in\n"
            f"  {SYSLINUX}\n"
            "reads character-identical to its counterpart in the GRUB menus,\n"
            "or rename the GRUB side to match. Do not change the GRUB --id\n"
            "values: grub.cfg selects its default entry by id, not by name."
        )
        return 1

    print(f"OK: all {len(bios)} BIOS menu entries are named identically in:")
    for menu in GRUB_MENUS:
        print(f"  - {menu.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
