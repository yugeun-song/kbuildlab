# fish completion for kbuildlab.  It asks kbuildlab itself (`kbuildlab
# __complete`, lib/cli.py) what may come next, so the candidates and their
# descriptions follow the checkout: commands, options, registered trees,
# tree.conf keys and the ports of live guests.

function __kbuildlab_complete
    set -l tokens (commandline -opc)
    set -l cur (commandline -ct)
    set -l prog $tokens[1]
    set -l args
    if test (count $tokens) -gt 1
        set args $tokens[2..-1]
    end
    set -l dirs 0
    set -l files 0
    set -l prefix ''
    for line in ($prog __complete $args "$cur" 2>/dev/null)
        set -l parts (string split \t -- $line)
        set -l tag $parts[1]
        switch $tag
            case @dirs
                set dirs 1
            case @files
                set files 1
            case @prefix
                set prefix $parts[2]
            case @nospace @message ''
                continue
            case '*'
                set -l val $parts[2]
                set -l desc ''
                if test (count $parts) -ge 3
                    set desc $parts[3]
                end
                if test -n "$desc"
                    printf '%s\t%s\n' "$val" "$desc"
                else
                    printf '%s\n' "$val"
                end
        end
    end
    set -l path (string replace -- "$prefix" '' "$cur")
    if test $files -eq 1
        __fish_complete_path "$path" | string replace -r '^' -- "$prefix"
    else if test $dirs -eq 1
        __fish_complete_directories "$path" | string replace -r '^' -- "$prefix"
    end
end

complete -c kbuildlab -f -a '(__kbuildlab_complete)'
