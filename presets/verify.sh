#!/usr/bin/env bash
# Read a built .config back and fail on anything the preset asked for that did
# not survive.
#
# This exists because the failure mode of a Kconfig fragment is silence.  A
# symbol whose `depends on` is unmet is not rejected -- it is dropped, and
# `make olddefconfig` writes a .config that simply does not mention it.  The
# build then succeeds and the feature is missing at runtime, which is where you
# find out.  Every line the preset states is checked here instead.
set -uo pipefail

CONFIG="${1:?usage: verify.sh <.config> <fragment> [fragment...]}"
shift
[[ -r "$CONFIG" ]] || {
    echo "verify: cannot read $CONFIG" >&2
    exit 2
}

fail=0
checked=0
absent=0
other=0
compiler=gcc
grep -q '^CONFIG_CC_IS_CLANG=y' "$CONFIG" && compiler=clang

state() { # state SYMBOL -> the line as .config has it, or ""
    grep -E "^(CONFIG_$1=|# CONFIG_$1 is not set)" "$CONFIG" | head -1
}

# Does this kernel DEFINE the symbol at all?
#
# A preset line that names a symbol the tree has never heard of is not drift: it
# is a preset written against a newer kernel being read back against an older
# one.  v4.6 has no DEBUG_INFO_DWARF5 (5.2), no DEBUG_INFO_BTF (5.2) and no
# DEBUG_INFO_COMPRESSED (5.14), so asking for them there can only ever fail --
# and reporting that as a regression trains the reader to ignore this output,
# which is the one thing a check like this cannot afford.
#
# Answered from the tree's own Kconfig files, so it stays true for whatever
# kernel is in front of it; asked only for symbols that are already missing, so
# the cost is a handful of greps rather than one per preset line.
SRC="$(cd -P "$(dirname "$CONFIG")" && pwd)"
symbol_exists() {
    [ -d "$SRC/arch" ] || return 0 # not a kernel tree: cannot tell, assume it does
    grep -rlqE "^[[:space:]]*(menu)?config[[:space:]]+$1([[:space:]]|\$)" \
        --include='Kconfig*' "$SRC" 2>/dev/null
}

# Which compiler the kernel offers a symbol with, one word for each place that
# defines it: gcc or clang when one of its `depends on` lines requires that one
# (CC_IS_GCC or !CC_IS_CLANG, alone or joined by &&), any otherwise.  A line
# with || or a negated group is left alone, since it may admit either compiler
# (!CC_IS_CLANG || AS_IS_LLVM lets clang in).  A symbol only the other compiler
# can have was never available to this tree, so it is no lost setting either;
# under clang, for one, DEBUG_SECTION_MISMATCH and READABLE_ASM, which take
# gcc-only flags.
symbol_compiler() { # symbol_compiler SYMBOL
    [ -d "$SRC/arch" ] || return 0
    grep -rlE "^[[:space:]]*(menu)?config[[:space:]]+$1([[:space:]]|\$)" \
        --include='Kconfig*' "$SRC" 2>/dev/null | xargs -r awk -v sym="$1" '
        function close_definition() {
            if (inside) print ((gcc && !clang) ? "gcc" : ((clang && !gcc) ? "clang" : "any"))
            inside = gcc = clang = 0
        }
        FNR == 1 { close_definition() }
        $1 ~ /^(menu)?config$/ { close_definition(); inside = ($2 == sym); next }
        $1 ~ /^(choice|endchoice|menu|endmenu|if|endif|source|comment|mainmenu)$/ { close_definition(); next }
        inside && $1 == "depends" && $2 == "on" {
            expr = $0
            sub(/^[[:space:]]*depends[[:space:]]+on[[:space:]]+/, "", expr)
            sub(/[[:space:]]*#.*$/, "", expr)
            if (expr ~ /\|\|/ || expr ~ /![[:space:]]*\(/) next
            gsub(/[()[:space:]]/, "", expr)
            n = split(expr, terms, "&&")
            for (i = 1; i <= n; i++) {
                if (terms[i] == "CC_IS_GCC" || terms[i] == "!CC_IS_CLANG") gcc = 1
                if (terms[i] == "CC_IS_CLANG" || terms[i] == "!CC_IS_GCC") clang = 1
            }
        }
        END { close_definition() }'
}

for frag in "$@"; do
    [[ -r "$frag" ]] || {
        echo "verify: cannot read $frag" >&2
        exit 2
    }
    while IFS= read -r line; do
        case "$line" in
            CONFIG_*=*)
                sym="${line%%=*}"
                sym="${sym#CONFIG_}"
                want="${line#*=}"
                checked=$((checked + 1))
                got="$(state "$sym")"
                if [[ -z "$got" ]]; then
                    offered=""
                    symbol_exists "$sym" && offered="$(symbol_compiler "$sym" | sort -u | tr '\n' ' ')"
                    if [[ -n "$offered" && " $offered" != *" any "* && " $offered" != *" $compiler "* ]]; then
                        printf 'COMPILER CONFIG_%s=%s\n         %s asks for it; this kernel offers it with %s only, and this tree\n         builds with %s\n' \
                            "$sym" "$want" "$(basename "$frag")" "${offered% }" "$compiler"
                        other=$((other + 1))
                    elif symbol_exists "$sym"; then
                        printf 'MISSING  CONFIG_%s=%s\n         asked for by %s, absent from the .config although this kernel\n         defines the symbol -- a `depends on` was not met, or another fragment overrode it\n' \
                            "$sym" "$want" "$(basename "$frag")"
                        fail=$((fail + 1))
                    else
                        printf 'ABSENT   CONFIG_%s=%s\n         %s asks for it; this kernel does not define the symbol at all,\n         so it is a preset written for a newer version, not a setting that was lost\n' \
                            "$sym" "$want" "$(basename "$frag")"
                        absent=$((absent + 1))
                    fi
                elif [[ "$got" != "CONFIG_$sym=$want" ]]; then
                    printf 'CHANGED  CONFIG_%s: asked %s, got %s  (%s)\n' \
                        "$sym" "$want" "${got#*=}" "$(basename "$frag")"
                    fail=$((fail + 1))
                fi
                ;;
            "# CONFIG_"*" is not set")
                sym="${line#\# CONFIG_}"
                sym="${sym% is not set}"
                checked=$((checked + 1))
                got="$(state "$sym")"
                if [[ -n "$got" && "$got" != "# CONFIG_$sym is not set" ]]; then
                    printf 'SET      CONFIG_%s: asked off, got %s  (%s)\n' \
                        "$sym" "${got#*=}" "$(basename "$frag")"
                    fail=$((fail + 1))
                fi
                # absent is fine for a negative: the symbol may not exist on
                # this architecture at all, which is the same outcome as off
                ;;
        esac
    done <"$frag"
done

notes=""
[[ $absent -gt 0 ]] && notes="$absent name symbols this kernel version does not define"
[[ $other -gt 0 ]] && notes="${notes:+$notes; }$other name symbols it offers with another compiler only"
if [[ $fail -gt 0 ]]; then
    printf '\nverify: %d of %d preset lines did not survive%s\n' "$fail" "$checked" "${notes:+ ($notes)}" >&2
    exit 1
fi
if [[ -n "$notes" ]]; then
    printf 'verify: %d of %d preset lines survived; %s\n' "$((checked - absent - other))" "$checked" "$notes"
else
    printf 'verify: all %d preset lines survived\n' "$checked"
fi
