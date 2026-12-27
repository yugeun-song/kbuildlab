# The kernel command line of a run: the words each source adds, qemu's own
# -append among them, and the KASLR switch on that line.  lib/run-qemu.sh sources
# this after lib/common.sh; tests/cmdline.py sources the two alone.
#
# A kernel built with CONFIG_RANDOMIZE_BASE takes its KASLR default from its own
# code and reads a word on its command line that changes it: nokaslr turns off a
# kernel that randomizes by default, and the x86 kernels of about v3.15 to v4.11
# that do not randomize by default under CONFIG_HIBERNATION read kaslr to turn it
# on.  Which words a kernel reads is looked up in its own arch code, so a tree of
# any version answers for itself.  A run takes the same two words wherever its
# command line comes from -- the tree's KASLR=, CMDLINE_EXTRA and a -append in its
# QEMU_ARGS; this run's --kaslr or --no-kaslr, --append and a -append given to
# qemu after -- -- and hands the kernel the one word, if any, that makes it do
# what was asked.  So the run state records what the guest does.

_KBL_KASLR_ASKS=()

# kbl_kaslr_ask LEVEL SOURCE ON: record that SOURCE asked for KASLR on (1) or off
# (0), at LEVEL tree (what the tree states) or run (what this run was given).
# An empty ON asks nothing.
kbl_kaslr_ask() { # kbl_kaslr_ask tree|run SOURCE 0|1|""
    case "$3" in
        "") return 0 ;;
        0 | 1) ;;
        *) die "$2 is '$3'; it is 0 or 1" ;;
    esac
    case "$1" in
        tree | run) _KBL_KASLR_ASKS+=("$1|$3|$2") ;;
        *) die "kbl_kaslr_ask: no level '$1'" ;;
    esac
}

# kbl_kaslr_ask_words LEVEL SOURCE TEXT...: record what the command-line words in
# TEXT... ask for: kaslr asks for KASLR on, nokaslr for it off.  Each TEXT may
# hold several words, as one --append or one -append does.
kbl_kaslr_ask_words() { # kbl_kaslr_ask_words tree|run SOURCE TEXT...
    local level="$1" source="$2" w
    shift 2
    while IFS= read -r w; do
        case "$w" in
            kaslr) kbl_kaslr_ask "$level" "$source $w" 1 ;;
            nokaslr) kbl_kaslr_ask "$level" "$source $w" 0 ;;
        esac
    done < <(_kbl_words "$@")
}

# _kbl_words TEXT...: the blank-separated words of TEXT..., one per line.
_kbl_words() {
    local t w
    local -a ws
    for t in "$@"; do
        read -r -a ws <<<"$t"
        for w in ${ws[@]+"${ws[@]}"}; do printf '%s\n' "$w"; done
    done
    return 0
}

# kbl_kaslr_decide: this run's answer when it asked, else the tree's, else off,
# left in _KBL_KASLR (0 or 1) and _KBL_KASLR_BY (what asked for it).  Two asks of
# one level that disagree are refused, naming both: neither silently wins.
kbl_kaslr_decide() {
    local level a rest on source first="" by=""
    _KBL_KASLR=0
    _KBL_KASLR_BY="the default"
    for level in run tree; do
        first=""
        for a in "${_KBL_KASLR_ASKS[@]+"${_KBL_KASLR_ASKS[@]}"}"; do
            [[ "${a%%|*}" == "$level" ]] || continue
            rest="${a#*|}"
            on="${rest%%|*}"
            source="${rest#*|}"
            if [[ -z "$first" ]]; then
                first="$on"
                by="$source"
            elif [[ "$on" != "$first" ]]; then
                die "KASLR: $by asks for it $(_kbl_onoff "$first"), and $source asks for it $(_kbl_onoff "$on"); give one"
            fi
        done
        if [[ -n "$first" ]]; then
            _KBL_KASLR="$first"
            _KBL_KASLR_BY="$by"
            return 0
        fi
    done
}
_kbl_onoff() { if (($1)); then printf 'on'; else printf 'off'; fi; }

# kbl_kaslr_words SRC IMAGE_REL: the KASLR words the kernel in SRC reads from its
# command line, one per line.  They are the string literals of its arch code: the
# directory the kernel image lies in (arch/X/boot/...), or else the one arch that
# kbuild generated headers for.
kbl_kaslr_words() { # kbl_kaslr_words SRC IMAGE_REL
    local src="$1" rel="$2" d
    local -a dirs=()
    if [[ "$rel" == arch/*/* ]]; then
        d="${rel#arch/}"
        dirs=("$src/arch/${d%%/*}")
    else
        for d in "$src"/arch/*/include/generated; do
            [[ -d "$d" ]] && dirs+=("${d%/include/generated}")
        done
    fi
    ((${#dirs[@]} == 1)) && [[ -d "${dirs[0]}" ]] \
        || die "KASLR: cannot tell which arch directory of $src the kernel was built from"
    grep -rhoE --include='*.[chS]' '"(no)?kaslr"' "${dirs[0]}" | tr -d '"' | sort -u
    return 0
}

# kbl_kaslr_word SRC IMAGE_REL ON: the word that makes the kernel in SRC run with
# KASLR on (ON=1) or off (ON=0), or nothing when that is what it does unasked.
kbl_kaslr_word() { # kbl_kaslr_word SRC IMAGE_REL 0|1
    local src="$1" rel="$2" on="$3" words
    if ! grep -qx 'CONFIG_RANDOMIZE_BASE=y' "$src/.config" 2>/dev/null; then
        ((on)) && die "KASLR: the kernel in $src was built without it (its .config has no
       CONFIG_RANDOMIZE_BASE=y), so no command line turns it on"
        return 0
    fi
    words="$(kbl_kaslr_words "$src" "$rel")" || exit 1
    if ((on)); then
        if grep -qx kaslr <<<"$words"; then
            printf 'kaslr\n'
        elif ! grep -qx nokaslr <<<"$words"; then
            die "KASLR: the arch code of $src reads neither kaslr nor nokaslr, so kbuildlab
       cannot tell whether this kernel randomizes"
        fi
    elif grep -qx nokaslr <<<"$words"; then
        printf 'nokaslr\n'
    elif ! grep -qx kaslr <<<"$words"; then
        die "KASLR: the arch code of $src reads neither kaslr nor nokaslr, so no command
       line turns its KASLR off"
    fi
    return 0
}

# kbl_cmdline_drop_kaslr TEXT...: the words of TEXT..., one per line, but the two
# KASLR words, which kbl_kaslr_word answers for.
kbl_cmdline_drop_kaslr() {
    local w
    while IFS= read -r w; do
        [[ "$w" == kaslr || "$w" == nokaslr ]] || printf '%s\n' "$w"
    done < <(_kbl_words "$@")
    return 0
}

# kbl_timer_word ARCH USE_KVM: the word that skips the x86 kernel's test of its
# timer, for an emulated guest.  The test counts a few milliseconds of timer ticks
# early in the boot.  A guest that has to wait for a CPU of a busy host loses ticks,
# and its kernel then panics: "timer doesn't work through Interrupt-remapped
# IO-APIC".  Under KVM the kernel skips the test by itself.
kbl_timer_word() { # kbl_timer_word ARCH 0|1
    if [[ "$1" == x86_64 && "$2" -eq 0 ]]; then printf 'no_timer_check\n'; fi
}

# kbl_qemu_take_append ARG...: qemu arguments with their -append taken out; the
# values go to _KBL_QEMU_APPEND and everything else, in order, to _KBL_QEMU_REST.
# The run owns the kernel's command line, which under u-boot and grub is not on
# qemu's command line at all, so a -append handed to qemu joins it in every boot
# mode instead of replacing it (direct) or being dropped (u-boot, uefi).
kbl_qemu_take_append() { # kbl_qemu_take_append ARG...
    _KBL_QEMU_APPEND=()
    _KBL_QEMU_REST=()
    while (($#)); do
        case "$1" in
            -append | --append)
                (($# > 1)) || die "qemu's $1 needs the command-line words after it"
                _KBL_QEMU_APPEND+=("$2")
                shift 2
                ;;
            *)
                _KBL_QEMU_REST+=("$1")
                shift
                ;;
        esac
    done
}
