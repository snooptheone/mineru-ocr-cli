#compdef muocr
# zsh completion for muocr: `muocr completions zsh > ~/.local/share/zsh/site-functions/_muocr` (a folder on $fpath),
# or `source <(muocr completions zsh)` after compinit
_muocr_ids() { local -a ids; ids=(${(f)"$(muocr list 2>/dev/null | cut -f1)"}); compadd -a ids }
_muocr() {
  local context state state_descr line; typeset -A opt_args
  _arguments -C \
    '(- *)'{-h,--help}'[show help]' \
    '-f[overwrite outputs, redo indexed files]' '-i[index the whole file]' '-m[with -i, also write the .md]' \
    '-o[output .md]:file:_files' '-p[pages to parse]:pages:' \
    '1: :->first' '*:: :->rest'
  case $state in
    first) _alternative 'commands:command:(status search read list merge forget completions)' 'files:file:_files' ;;
    rest) case $line[1] in
      search) _arguments '-n[number of hits]:n:' '--doc[one document only]:id:_muocr_ids' ':query:' ;;
      read) _arguments '--image[save the figure crop]' '-o[file for --image]:file:_files' ':locator:' ;;
      merge) _arguments ':keep id:_muocr_ids' ':drop id:_muocr_ids' ;;
      forget) _arguments ':id:_muocr_ids' ;;
      completions) _values shell bash zsh fish ;;
      list) ;;
      *) _files ;;
    esac ;;
  esac
}
# Autoloaded from $fpath this file is the body of _muocr: call it. Sourced (eval, .zshrc): register it.
if [[ $funcstack[1] == _muocr ]]; then _muocr "$@"; elif (( $+functions[compdef] )); then compdef _muocr muocr; fi
