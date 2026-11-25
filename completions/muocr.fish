# fish completion for muocr: `muocr completions fish > ~/.config/fish/completions/muocr.fish`
function __muocr_ids; muocr list 2>/dev/null | cut -f1; end
complete -c muocr -n __fish_use_subcommand -xa 'status search read list cite merge forget completions'
complete -c muocr -n __fish_use_subcommand -F
complete -c muocr -s h -l help -d 'show help'
complete -c muocr -s f -d 'overwrite outputs; with -i redo indexed files'
complete -c muocr -s i -d 'index the whole file'
complete -c muocr -s m -d 'with -i, also write the .md'
complete -c muocr -s o -r -F -d 'output file'
complete -c muocr -s p -x -d 'pages to parse'
complete -c muocr -n '__fish_seen_subcommand_from status' -F
complete -c muocr -n '__fish_seen_subcommand_from search' -s n -x -d 'number of hits'
complete -c muocr -n '__fish_seen_subcommand_from search' -l doc -xa '(__muocr_ids)' -d 'one document only'
complete -c muocr -n '__fish_seen_subcommand_from read' -l image -d 'save the figure crop'
complete -c muocr -n '__fish_seen_subcommand_from cite merge forget' -xa '(__muocr_ids)'
complete -c muocr -n '__fish_seen_subcommand_from completions' -xa 'bash zsh fish'
complete -c muocr -n '__fish_seen_subcommand_from cite' -l doi -l detect -l set -l yes -l csl -l bibtex -l abnt -l all
complete -c muocr -n '__fish_seen_subcommand_from cite' -s f
