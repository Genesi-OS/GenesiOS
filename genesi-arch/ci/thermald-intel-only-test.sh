#!/usr/bin/env bash
# thermald-intel-only-test.sh -- thermald reaches Intel laptops and nothing else.
#
# Plays genesi-settings' genesi-intel-laptop against fake /proc/cpuinfo and
# /sys/class/power_supply trees: AMD, a mixed/garbled cpuinfo, a desktop, a VM,
# an empty file all say no; only an Intel CPU with a battery on bare metal says
# yes. Then checks the wiring that depends on that answer: the thermald drop-in
# calls it with --cpu-only, the PKGBUILD installs both where they are named,
# and the installer step is declared, sequenced, non-aborting and gated by it.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PKG="$ROOT/genesi-arch/packages/genesi-settings"
SCRIPT="$PKG/genesi-intel-laptop"
CAL="$ROOT/genesi-calamares-config-full/etc/calamares"
fails=0
ok()   { echo "  ok   $1"; }
bad()  { echo "  FAIL $1"; fails=$((fails + 1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

cpu() {   # cpu <file> <vendor>... -- one processor block per vendor
    : > "$1"; shift
    local i=0
    for v in "$@"; do
        printf 'processor\t: %d\nvendor_id\t: %s\nmodel name\t: x\n\n' "$i" "$v" >> "$tmp/$CPUFILE"
        i=$((i + 1))
    done
}
psu() {   # psu <dir> <type>...
    rm -rf "$1"; mkdir -p "$1"
    local d="$1"; shift
    local i=0
    for t in "$@"; do
        mkdir -p "$d/s$i"; printf '%s\n' "$t" > "$d/s$i/type"; i=$((i + 1))
    done
}
ask() {   # ask <expected 0|1> <name> <virt> [--cpu-only]
    local want="$1" name="$2" virt="$3"; shift 3
    GENESI_CPUINFO="$tmp/$CPUFILE" GENESI_POWER_SUPPLY="$tmp/psu" GENESI_VIRT="$virt" \
        sh "$SCRIPT" "$@" >/dev/null 2>&1
    local got=$?
    if [ "$got" = "$want" ]; then ok "$name"; else bad "$name (exit $got, wanted $want)"; fi
}

echo "== who gets thermald =="
CPUFILE=cpu
cpu "$tmp/cpu" GenuineIntel GenuineIntel GenuineIntel GenuineIntel
psu "$tmp/psu" Mains Battery
ask 0 "Intel laptop on bare metal: yes" 0
psu "$tmp/psu" Mains
ask 1 "Intel desktop (no battery): no" 0
psu "$tmp/psu" Mains Battery
ask 1 "Intel laptop inside a VM: no" 1
cpu "$tmp/cpu" AuthenticAMD AuthenticAMD
ask 1 "AMD laptop: no" 0
ask 1 "AMD with --cpu-only (the service check): no" 0 --cpu-only
cpu "$tmp/cpu" HygonGenuine
ask 1 "Hygon (an AMD-derived x86): no" 0 --cpu-only
cpu "$tmp/cpu" GenuineIntel AuthenticAMD
ask 1 "a cpuinfo with ANY non-Intel vendor: no" 0 --cpu-only
cpu "$tmp/cpu" GenuineIntelX
ask 1 "a vendor that only starts with GenuineIntel: no" 0 --cpu-only
: > "$tmp/cpu"
ask 1 "an empty cpuinfo: no" 0 --cpu-only
rm -f "$tmp/cpu"
ask 1 "no cpuinfo at all: no" 0 --cpu-only
printf 'processor\t: 0\nCPU implementer\t: 0x41\n' > "$tmp/cpu"
ask 1 "an ARM cpuinfo (no vendor_id): no" 0 --cpu-only
cpu "$tmp/cpu" GenuineIntel
ask 0 "Intel with --cpu-only, even on a desktop: yes" 0 --cpu-only
psu "$tmp/psu"
cpu "$tmp/cpu" GenuineIntel
ask 1 "Intel with an empty power_supply: no" 0

echo "== wiring =="
CONF="$PKG/10-genesi-intel-only.conf"
code() { grep -v '^[[:space:]]*#' "$1" 2>/dev/null; }
if code "$CONF" | grep -qx 'ExecCondition=/usr/lib/genesi/genesi-intel-laptop --cpu-only'; then
    ok "thermald.service re-checks the CPU before every start"
else
    bad "the drop-in does not run genesi-intel-laptop --cpu-only as ExecCondition"
fi
if code "$CONF" | grep -qx '\[Service\]'; then ok "...inside [Service]"; else bad "the drop-in has no [Service] section"; fi
PB="$(code "$PKG/PKGBUILD")"
if printf '%s' "$PB" | grep -q 'usr/lib/genesi/genesi-intel-laptop' \
   && printf '%s' "$PB" | grep -q 'usr/lib/systemd/system/thermald.service.d/10-genesi-intel-only.conf'; then
    ok "genesi-settings installs the script and the drop-in where they are named"
else
    bad "genesi-settings' PKGBUILD does not install both files at their paths"
fi
if printf '%s' "$PB" | grep -qE "^[[:space:]]*'?thermald'?[[:space:]]*\$|depends=.*thermald"; then
    bad "genesi-settings depends on thermald: it would reach AMD machines"
else
    ok "genesi-settings does NOT pull thermald in (AMD machines never get it)"
fi

if [ -d "$CAL" ]; then
    SET="$(code "$CAL/settings.conf")"
    if printf '%s\n' "$SET" | grep -q 'id:[[:space:]]*genesi_thermal' \
       && printf '%s\n' "$SET" | grep -q 'config:[[:space:]]*shellprocess_genesi_thermal.conf'; then
        ok "the installer step is declared (an undeclared instance is silently skipped)"
    else
        bad "settings.conf does not declare the genesi_thermal instance"
    fi
    seq="$(printf '%s\n' "$SET" | grep -nE 'packages@online|shellprocess@genesi_thermal' | cut -d: -f1 | tr '\n' ' ')"
    set -- $seq
    if [ $# -eq 2 ] && [ "$1" -lt "$2" ]; then
        ok "...and runs after packages@online, once genesi-settings is installed"
    else
        bad "shellprocess@genesi_thermal is missing from exec or runs before packages@online"
    fi
    STEP="$(code "$CAL/modules/shellprocess_genesi_thermal.conf")"
    if printf '%s\n' "$STEP" | grep -q '^ - "-/bin/sh -c '"'"'if /usr/lib/genesi/genesi-intel-laptop; then pacman -S'; then
        ok "...non-aborting, and installs thermald only when the check says yes"
    else
        bad "the installer step is not '-'-prefixed or not gated by genesi-intel-laptop"
    fi
    if grep -rqE '^[[:space:]]*-[[:space:]]*thermald[[:space:]]*$' "$CAL/modules/netinstall.yaml" "$CAL/modules/pacstrap.conf" 2>/dev/null; then
        bad "thermald is in a package list: it would be installed on every machine"
    else
        ok "thermald is in no package list"
    fi
else
    echo "  SKIP the installer config (genesi-calamares-config-full not checked out)"
fi

echo
if [ "$fails" -gt 0 ]; then echo "thermald intel-only: $fails failure(s)"; exit 1; fi
echo "thermald intel-only: OK"
