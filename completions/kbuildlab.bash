# bash completion for kbuildlab.  It asks kbuildlab itself (`kbuildlab
# __complete`, lib/cli.py) what may come next, so the candidates follow the
# checkout: commands, options, registered trees, tree.conf keys and their values
# and the ports of live guests.  Where several fit, the listing says what each
# is; where none does, it says what is expected.  bash-completion loads it by
# name; sourcing it works too.

# The words before the cursor as they were typed: readline cuts one at each `=`
# and `:`.  Left in words, the one being completed in cur.
_kbuildlab_words() {
    local line=${COMP_LINE:0:COMP_POINT} w i gap last=
    words=()
    for ((i = 0; i <= COMP_CWORD; i++)); do
        w=${COMP_WORDS[i]}
        gap=${line%%[![:space:]]*}
        line=${line#"$gap"}
        ((i < COMP_CWORD)) || w=$line
        line=${line#"$w"}
        if [[ -z $gap && $i -gt 0 && ($last == *[=:] || $w == [=:]*) ]]; then
            words[${#words[@]} - 1]+=$w
        else
            words+=("$w")
        fi
        last=$w
    done
    cur=${words[${#words[@]} - 1]}
}

_kbuildlab() {
    local cur line tag rest value head=
    local dirs=0 files=0 nospace=0 prefix= msg=
    local -a words=() values=() descs=() paths=()
    _kbuildlab_words
    while IFS= read -r line; do
        tag=${line%%$'\t'*} rest=${line#*$'\t'}
        case $tag in
            @dirs) dirs=1 ;;
            @files) files=1 ;;
            @prefix) prefix=$rest ;;
            @nospace) nospace=1 ;;
            @message) msg=$rest ;;
            '') ;;
            *)
                value=${rest%%$'\t'*}
                [[ $value == "$cur"* ]] || continue
                values+=("$value")
                descs+=("${rest#*$'\t'}")
                ;;
        esac
    done < <("${words[0]/#\~/$HOME}" __complete "${words[@]:1:${#words[@]}-2}" "$cur" 2>/dev/null)
    if ((dirs || files)) && [[ $cur == "$prefix"* ]]; then
        if ((files)); then rest=-f; else rest=-d; fi
        while IFS= read -r line; do paths+=("$prefix$line"); done < <(compgen "$rest" -- "${cur#"$prefix"}")
    fi
    # readline replaces only what follows the last word break.
    [[ $COMP_WORDBREAKS == *=* && $cur == *=* ]] && head=${cur%"${cur##*=}"}
    [[ $COMP_WORDBREAKS == *:* && $cur == *:* && ${#head} -lt ${#cur} ]] && line=${cur%"${cur##*:}"} \
        && ((${#line} > ${#head})) && head=$line
    values=("${values[@]#"$head"}") paths=("${paths[@]#"$head"}")
    COMPREPLY=("${values[@]}" "${paths[@]}")
    compopt -o nosort 2>/dev/null
    if ((${#paths[@]})); then
        compopt -o filenames 2>/dev/null
    elif ((${#COMPREPLY[@]} == 0)); then
        # Two entries that share no beginning are listed and never inserted.
        [[ -z $msg ]] || COMPREPLY=("[$msg]" " ")
    elif [[ $COMP_TYPE == 63 || $COMP_TYPE == 33 ]] && ((${#values[@]} > 1)); then
        local i width=0 room=$((${COLUMNS:-80} - 1))
        for value in "${values[@]}"; do ((${#value} > width)) && width=${#value}; done
        for i in "${!values[@]}"; do
            [[ -n ${descs[i]} ]] || continue
            printf -v line '%-*s  (%s)' "$width" "${values[i]}" "${descs[i]}"
            ((${#line} > room)) && line="${line:0:room-4}...)"
            COMPREPLY[i]=$line
        done
        [[ -z $msg ]] || COMPREPLY+=("[$msg]")
    fi
    ((nospace)) && compopt -o nospace 2>/dev/null
    return 0
}
complete -F _kbuildlab kbuildlab
