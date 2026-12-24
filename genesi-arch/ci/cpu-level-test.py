#!/usr/bin/env python3
"""
cpu-level-test.py - does anything we ship refuse to start on an older CPU?

An x86 binary can carry a note saying which CPU level it needs. The dynamic
loader reads it before running a single instruction, and on a CPU below that
level it stops with:

    CPU ISA level is lower than required

On 2026-12-22 a user with an i3-2350M (x86-64-v2) hit exactly that on
/usr/bin/calamares: the ISO booted and the installer would not open. Our own
code was compiled for baseline x86-64, as publish-packages.yml pins. The note
came from the C library's startup object, which the linker puts into every
EXECUTABLE and which, in the cachyos-v3 container, is itself a v3 build. No
compiler flag of ours can change that, and shared libraries do not get it, so
checking flags, package names or .so files all said "fine".

So this reads the note out of the finished files.

Usage:
    cpu-level-test.py <dir | file.pkg.tar.zst> [...]
    cpu-level-test.py --self-test

Exit codes:
    0  everything starts on any x86-64 CPU
    1  something needs a newer CPU  -> do not publish
    2  could not be checked (nothing to look at)
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile

PT_NOTE = 4
PT_GNU_PROPERTY = 0x6474E553
NT_GNU_PROPERTY_TYPE_0 = 5
X86_ISA_1_NEEDED = 0xC0008002
BASELINE = 1
LEVELS = ((8, "x86-64-v4"), (4, "x86-64-v3"), (2, "x86-64-v2"))

# glibc picks these per CPU at run time, so they are allowed to be newer.
PER_CPU_DIRS = ("glibc-hwcaps",)


def _isa_needed(path):
    """The needed-ISA bits of a 64-bit ELF (0 when it carries no such note).

    None when the file is not a 64-bit little-endian ELF.
    """
    with open(path, "rb") as fh:
        head = fh.read(64)
        if len(head) < 64 or head[:6] != b"\x7fELF\x02\x01":
            return None
        phoff, = struct.unpack_from("<Q", head, 0x20)
        phentsize, phnum = struct.unpack_from("<HH", head, 0x36)
        if phentsize < 56:
            return 0
        fh.seek(phoff)
        table = fh.read(phentsize * phnum)
        bits = 0
        for i in range(len(table) // phentsize):
            off = i * phentsize
            p_type, = struct.unpack_from("<I", table, off)
            if p_type not in (PT_NOTE, PT_GNU_PROPERTY):
                continue
            p_offset, = struct.unpack_from("<Q", table, off + 0x08)
            p_filesz, = struct.unpack_from("<Q", table, off + 0x20)
            p_align, = struct.unpack_from("<Q", table, off + 0x30)
            fh.seek(p_offset)
            bits |= _notes(fh.read(p_filesz), 8 if p_align == 8 else 4)
        return bits


def _notes(blob, align):
    def pad(n):
        return (n + align - 1) & ~(align - 1)

    bits = pos = 0
    while pos + 12 <= len(blob):
        namesz, descsz, ntype = struct.unpack_from("<III", blob, pos)
        name = blob[pos + 12:pos + 12 + namesz]
        desc_at = pad(pos + 12 + namesz)
        desc = blob[desc_at:desc_at + descsz]
        pos = pad(desc_at + descsz)
        if ntype != NT_GNU_PROPERTY_TYPE_0 or name != b"GNU\x00":
            continue
        p = 0
        while p + 8 <= len(desc):
            pr_type, pr_size = struct.unpack_from("<II", desc, p)
            if pr_type == X86_ISA_1_NEEDED and pr_size == 4:
                bits |= struct.unpack_from("<I", desc, p + 8)[0]
            p += 8 + ((pr_size + 7) & ~7)
    return bits


def _level(bits):
    for bit, name in LEVELS:
        if bits & bit:
            return name
    return "baseline" if bits & BASELINE else "none"


def scan(root):
    """Return (number of ELF files read, {relative path: level needed})."""
    read, bad = 0, {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PER_CPU_DIRS]
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            try:
                bits = _isa_needed(full)
            except OSError:
                continue
            if bits is None:
                continue
            read += 1
            if bits & ~BASELINE:
                bad[os.path.relpath(full, root).replace(os.sep, "/")] = _level(bits)
    return read, bad


def main(targets):
    if not targets:
        print(__doc__)
        return 2
    read, bad = 0, {}
    for target in targets:
        if os.path.isdir(target):
            n, b = scan(target)
            label = ""
        elif os.path.isfile(target):
            tmp = tempfile.mkdtemp(prefix="cpu-level-")
            try:
                # bsdtar ships with pacman and reads .zst by itself.
                subprocess.run(["bsdtar", "-xf", target, "-C", tmp], check=True)
                n, b = scan(tmp)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            label = os.path.basename(target) + ": "
        else:
            print(f"::warning::cpu-level-test: {target} does not exist")
            continue
        read += n
        bad.update({label + k: v for k, v in b.items()})

    print(f"cpu level: {read} ELF files read")
    if bad:
        for path, level in sorted(bad.items()):
            print(f"  NEEDS {level}  {path}")
        print(f"::error::{len(bad)} file(s) refuse to start on older CPUs "
              "(\"CPU ISA level is lower than required\"). Build them in the "
              "cachyos/cachyos container, not cachyos-v3: the C startup "
              "object linked into every executable carries this mark.")
        return 1
    if not read:
        print("::warning::cpu-level-test found no ELF files - nothing verified")
        return 2
    print("cpu level: OK, all of it starts on any x86-64 CPU")
    return 0


# -- Self test ----------------------------------------------------------------


def _fake_elf(isa=None):
    """A minimal ELF header with, optionally, a needed-ISA note."""
    note = b""
    if isa is not None:
        prop = struct.pack("<IIII", X86_ISA_1_NEEDED, 4, isa, 0)
        note = struct.pack("<III", 4, len(prop),
                           NT_GNU_PROPERTY_TYPE_0) + b"GNU\x00" + prop
    header = bytearray(64)
    header[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<Q", header, 0x20, 64)
    struct.pack_into("<HH", header, 0x36, 56, 1)
    phdr = struct.pack("<IIQQQQQQ", PT_GNU_PROPERTY, 4, 120, 0, 0,
                       len(note), len(note), 8)
    return bytes(header) + phdr + note


def self_test():
    cases = {
        "usr/bin/plain": (_fake_elf(), None),
        "usr/bin/baseline": (_fake_elf(1), None),
        "usr/bin/v2": (_fake_elf(1 | 2), "x86-64-v2"),
        "usr/bin/v3": (_fake_elf(1 | 2 | 4), "x86-64-v3"),
        "usr/bin/v4": (_fake_elf(1 | 2 | 4 | 8), "x86-64-v4"),
        "usr/bin/script": (b"#!/bin/sh\n" + b"x" * 100, None),
        "usr/lib/glibc-hwcaps/x86-64-v3/lib.so": (_fake_elf(7), None),
    }
    tmp = tempfile.mkdtemp(prefix="cpu-level-")
    try:
        for rel, (data, _) in cases.items():
            full = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as fh:
                fh.write(data)
        read, bad = scan(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    want = {k: v for k, (_, v) in cases.items() if v}
    if bad != want or read != 5:
        print(f"::error::self-test: read {read} (want 5), got {bad}, want {want}")
        return 1
    print("cpu level self-test: OK")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    sys.exit(main(sys.argv[1:]))
