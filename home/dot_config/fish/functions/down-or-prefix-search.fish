# fish's down-or-search, with a prefix match in place of a substring match.
function down-or-prefix-search --description 'Search history forward by prefix, or move down one line'
    if commandline --search-mode
        commandline -f history-prefix-search-forward
    else if commandline --paging-mode; or test (commandline -L) -ne (count (commandline))
        commandline -f down-line
    else
        commandline -f history-prefix-search-forward
    end
end
