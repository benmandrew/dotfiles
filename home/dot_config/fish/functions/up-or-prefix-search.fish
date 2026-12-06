# fish's up-or-search, with a prefix match in place of a substring match.
function up-or-prefix-search --description 'Search history back by prefix, or move up one line'
    if commandline --search-mode
        commandline -f history-prefix-search-backward
    else if commandline --paging-mode; or test (commandline -L) -ne 1
        commandline -f up-line
    else
        commandline -f history-prefix-search-backward
    end
end
