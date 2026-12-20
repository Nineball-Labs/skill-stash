#!/usr/bin/env python3
"""Print a shell completion script for stash-skill.

  eval "$(stash-skill completion bash)"    # add to ~/.bashrc
  source <(stash-skill completion zsh)     # add to ~/.zshrc, after compinit

The scripts complete the subcommands, preset commands, the common options,
--kind values and directory arguments. They are plain shell, printed once.
"""

from __future__ import annotations

import argparse
import sys

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

# Keep in step with the dispatch in the stash-skill launcher.
SUBCOMMANDS = (
    "import-settings", "preset", "setup", "update", "list", "show", "remove",
    "doctor", "sync", "completion",
)
PRESET_COMMANDS = ("add", "remove", "list", "show", "install")

BASH = """\
_stash_skill() {
  local cur prev
  cur="${COMP_WORDS[COMP_CWORD]}"
  prev="${COMP_WORDS[COMP_CWORD-1]}"
  local subcommands="@SUBCOMMANDS@"
  local preset_commands="@PRESET@"

  case "$prev" in
    preset) COMPREPLY=( $(compgen -W "$preset_commands" -- "$cur") ); return ;;
    update) COMPREPLY=( $(compgen -W "--check" -- "$cur") ); return ;;
    completion) COMPREPLY=( $(compgen -W "bash zsh" -- "$cur") ); return ;;
    --kind) COMPREPLY=( $(compgen -W "skill setting" -- "$cur") ); return ;;
    --library-dir|--to|--search-dir) COMPREPLY=( $(compgen -d -- "$cur") ); return ;;
  esac

  if [ "$COMP_CWORD" -eq 1 ]; then
    COMPREPLY=( $(compgen -W "$subcommands" -- "$cur") $(compgen -f -- "$cur") )
    return
  fi

  case "${COMP_WORDS[1]}" in
    preset)
      [ "$COMP_CWORD" -eq 2 ] && COMPREPLY=( $(compgen -W "$preset_commands" -- "$cur") ) ;;
    setup) COMPREPLY=( $(compgen -W "--global --models --roles-only --detect --set --model --yes --force --no-claude --save --from --library-dir" -- "$cur") $(compgen -d -- "$cur") ) ;;
    update) COMPREPLY=( $(compgen -W "--check --branch" -- "$cur") ) ;;
    list|show) COMPREPLY=( $(compgen -W "--kind --json --library-dir" -- "$cur") ) ;;
    remove) COMPREPLY=( $(compgen -W "--kind --force --yes --dry-run --library-dir" -- "$cur") ) ;;
    doctor) COMPREPLY=( $(compgen -W "--json --library-dir" -- "$cur") ) ;;
    sync) COMPREPLY=( $(compgen -W "--search-dir --dry-run --yes --library-dir" -- "$cur") ) ;;
    *) COMPREPLY=( $(compgen -f -- "$cur") ) ;;
  esac
}
complete -F _stash_skill stash-skill
"""

ZSH = """\
#compdef stash-skill
_stash_skill() {
  local -a subcommands preset_commands
  subcommands=(@SUBCOMMANDS@)
  preset_commands=(@PRESET@)

  case $words[-1] in
    --kind) _values 'kind' skill setting; return ;;
    --library-dir|--to|--search-dir) _files -/; return ;;
  esac

  if (( CURRENT == 2 )); then
    _describe 'command' subcommands
    _files
    return
  fi

  case $words[2] in
    preset)
      if (( CURRENT == 3 )); then _describe 'preset command' preset_commands; fi ;;
    update) _values 'option' --check --branch ;;
    completion) _values 'shell' bash zsh ;;
    setup) _values 'option' --global --models --roles-only --detect --set --model --yes --force --no-claude --save --from --library-dir; _files ;;
    list|show) _values 'option' --kind --json --library-dir; _files ;;
    remove) _values 'option' --kind --force --yes --dry-run --library-dir; _files ;;
    doctor) _values 'option' --json --library-dir; _files ;;
    sync) _values 'option' --search-dir --dry-run --yes --library-dir; _files ;;
    *) _files ;;
  esac
}
_stash_skill "$@"
"""


def render(shell: str) -> str:
    template = BASH if shell == "bash" else ZSH
    return (
        template.replace("@SUBCOMMANDS@", " ".join(SUBCOMMANDS))
        .replace("@PRESET@", " ".join(PRESET_COMMANDS))
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="stash-skill completion",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("shell", choices=("bash", "zsh"), help="shell to print a completion script for")
    args = parser.parse_args()
    sys.stdout.write(render(args.shell))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
