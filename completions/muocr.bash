# bash completion for muocr: source it, or `muocr completions bash > ~/.local/share/bash-completion/completions/muocr`
_muocr_ids() { muocr list 2>/dev/null | cut -f1; }
_muocr() {
  local cur="${COMP_WORDS[COMP_CWORD]}" prev="${COMP_WORDS[COMP_CWORD-1]}" sub="${COMP_WORDS[1]}"
  local subs="status search read list cite merge forget completions"
  COMPREPLY=()
  case "$prev" in
    --doc) COMPREPLY=($(compgen -W "$(_muocr_ids)" -- "$cur")); return ;;
    -n|-p) return ;;
    -o) compopt -o filenames 2>/dev/null; mapfile -t COMPREPLY < <(compgen -f -- "$cur"); return ;;
  esac
  case "$sub" in
    search) COMPREPLY=($(compgen -W "-n --doc" -- "$cur")) ;;
    read) COMPREPLY=($(compgen -W "--image -o" -- "$cur")) ;;
    cite) if [[ "$cur" == -* ]]; then COMPREPLY=($(compgen -W "--doi --detect --set --yes -f --csl --bibtex --abnt --all" -- "$cur")); else COMPREPLY=($(compgen -W "$(_muocr_ids)" -- "$cur")); fi ;;
    merge|forget) COMPREPLY=($(compgen -W "$(_muocr_ids)" -- "$cur")) ;;
    completions) COMPREPLY=($(compgen -W "bash zsh fish" -- "$cur")) ;;
    list) ;;
    *)
      if [[ "$cur" == -* ]]; then
        COMPREPLY=($(compgen -W "-f -i -m -o -p -h --help" -- "$cur"))
      else
        compopt -o filenames 2>/dev/null
        mapfile -t COMPREPLY < <(compgen -f -- "$cur")
        if [[ $COMP_CWORD -eq 1 ]]; then COMPREPLY+=($(compgen -W "$subs" -- "$cur")); fi
      fi ;;
  esac
}
complete -F _muocr muocr
