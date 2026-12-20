# skill-stash

`stash-skill` is a small command-line tool that saves copies of AI agent
**skills** (directories containing a `SKILL.md`) and **settings files** (JSON)
into a library directory of your choice, and keeps a `catalog.json` that
records where each item came from and where to reinstall it.

**Presets** group saved skills and settings under a name and install them back
into place with one command.

**Setup** prepares a project for working with a team of agent roles
(orchestrator, planner, builder, reviewers, file assistant, Git worker): it
asks for the project profile, then the model each role runs on, then writes
the routing rules and one agent per role.

This repository contains only the tool. It ships no skills or settings: you
supply what you want to save. The only bundled content is the generic,
project-neutral role templates `setup` renders, which you can replace with
your own.

Linux only. POSIX `sh` and Python 3 standard library; no other dependencies.

## Prerequisites

- Linux with a POSIX `sh`
- `python3` on your `PATH` (developed and tested with Python 3.14; only the
  standard library is used)

## Install

From a checkout of this repository:

```sh
./install-stash-skill
```

This creates a symlink `~/.local/bin/stash-skill` pointing at the launcher in
this checkout, so keep the checkout where it is. Make sure `~/.local/bin` is on
your `PATH` (the installer tells you if it is not).

The installer is safe to re-run. It only ever creates a symlink named
`stash-skill`, and it refuses to replace any existing file or symlink that it
did not create. Options:

```sh
./install-stash-skill --bin-dir ~/bin   # install somewhere else
./install-stash-skill --uninstall       # remove our symlink (only ours)
```

You can also skip installing and run `./stash-skill` directly; the launcher
finds its own location, including when called through a symlink.

## Interactive mode

On a terminal, `stash-skill` with no arguments opens a menu instead of the
plain CLI:

```
$ stash-skill
┌  stash-skill
│
◆  What would you like to do?
│  ● Save a skill
│  ○ Import settings
│  ○ Browse/show/remove library items
│  ○ Create/edit/install a preset
│  ○ Set up agent roles for a project
│  ○ Doctor
│  ○ Update
│  ○ Quit
└
```

`stash-skill --library-dir DIR` (or `--library-dir=DIR`) and
`stash-skill --no-color` (alone or together) open the same menu; anything else
dispatches exactly as described below. The entries cover every task: save a
skill, import settings, browse/show/remove library items, create/edit/install
presets, set up agent roles, doctor and update.

Keys: arrow keys move, space toggles a checkbox, Enter confirms, Esc backs out
of the current step or flow (from the top menu it quits with `Bye`; at a
missing-argument prompt it reprints the usage error and exits 2), and Ctrl-C
cancels with exit code 130.

A command that is missing required input prompts for it on a terminal too: for
example `stash-skill preset` asks which preset command to run. Invalid input
still prints the normal error and exits 2; only argparse's missing-argument
error is replaced by a prompt.

The menu and prompts need a real terminal. When input or output is redirected,
in a pipe, or `TERM=dumb`, every command behaves exactly as before, so scripts
and `--json` output are unaffected. Colors are off for `NO_COLOR`,
`--no-color`, `TERM=dumb` or when output is not a terminal, and glyphs fall
back to ASCII when the terminal's encoding cannot show them.

`tui` is an ordinary skill name now: the earlier curses TUI is gone, so the
launcher no longer reserves it.

## Where saved content goes

By default everything is stored under the XDG data directory:

```
${XDG_DATA_HOME:-~/.local/share}/skill-stash/
├── catalog.json           saved items, presets and their install records
├── skills/<name>/...      saved skills
└── config/<name>.json     saved settings files
```

(An empty or non-absolute `XDG_DATA_HOME` is ignored, as the XDG spec says.)
Pass `--library-dir DIR` to either command to use a different directory, for
example one inside a private Git repository you manage yourself. Files are
created readable only by you (mode 0600 / directories 0700). Nothing is ever
written to the tool's own checkout.

## Save a skill

Pass the path to a skill directory:

```sh
stash-skill ~/some/place/my-skill
stash-skill ./my-skill --library-dir ~/backups/ai
stash-skill ./my-skill --source https://example.com/owner/repo --install-to '~/.claude/skills/my-skill'
```

Or pass just the name of an installed skill. The name is looked up in every
`--search-dir DIR` you give (each is a folder that contains skill folders), and
then in the usual locations under both the current directory and your home
directory: `.agents/skills`, `.claude/skills`, `.opencode/skills`,
`.config/opencode/skills`, and `skills`. If several installs match, the most
recently modified `SKILL.md` wins.

```sh
stash-skill my-skill --search-dir ~/work/shared-skills --search-dir ~/other
```

Behavior:

- The skill is copied to `<library>/skills/<name>/` (the name is the directory
  name, lowercased and made filesystem-safe) and recorded in `catalog.json`
  with its source (from `--source`, or a Skills CLI lockfile if one is found,
  otherwise "not recorded by installer") and install location.
- It never overwrites: if the skill is already saved, the command stops.
- Symlinks inside a skill are refused rather than followed.
- These are skipped and reported (file or directory names, matched
  case-insensitively): `.git`, `backups`, `cache`, `node_modules`, `sessions`,
  `telemetry`, and these credential-looking names:
  - `.env` and `.env.<anything>`
  - `credential` or `credentials`, optionally with a leading `.` and/or a
    `.<extension>` (for example `credentials.json`, `.credentials`)
  - `auth.json`
  - `secret` or `secrets`, optionally with a `.<extension>`
  - `token` or `tokens`, optionally followed by `.json`
  - anything ending in `.key`, `.pem`, `.p12` or `.pfx`
- The copy is staged and moved into place, so a refused skill saves nothing.

## Save every installed skill at once

```sh
stash-skill sync --dry-run            # list what would be saved
stash-skill sync                      # ask once, then save
stash-skill sync --yes                # no question
stash-skill sync --search-dir ~/team-skills
```

`sync` scans the usual skill locations (`.agents/skills`, `.claude/skills`,
`.opencode/skills`, `.config/opencode/skills`, `skills`, under both the current
directory and your home directory) plus any `--search-dir`. When the same
skill name is installed in several places, the newest `SKILL.md` wins, exactly
like `stash-skill <name>` lookup. Names already in the library are skipped.
Each new skill is saved with the normal checks (credential scan, symlink
refusal, staging) and its found location recorded as the install location. One
refused skill is reported and the rest are still saved; the exit code is 1
when any failed.

## Save settings files

Name the JSON files you want to keep:

```sh
stash-skill import-settings ~/.claude/settings.json
stash-skill import-settings ~/.config/opencode/opencode.json --name opencode-global
```

Each file is saved as `<library>/config/<name>.json` (name derived from the
file name, or `--name` for a single file) and recorded in `catalog.json`. All
files are checked before any is written. Re-running with the same file
refreshes it. Replacing a saved file that came from a *different* source needs
`--force`. Settings are only copied into the library; live config files are
never modified or installed. Pass the real file path, not a symlink to it.

The launcher reserves `import-settings`, `preset`, `setup`, `update`, `list`,
`show`, `remove`, `doctor`, `sync` and `completion` as subcommands.
If you have a skill folder literally named one of those, call
`scripts/save-skill.py` directly or pass its path, e.g. `./preset`.

## Presets

A preset is a named selection of already-saved skills and settings files.
Presets reference members by name — the library stays the source of truth —
so a preset never goes stale when you re-save a member.

```sh
stash-skill preset add frontend my-skill css-helper --settings claude-global
stash-skill preset list
stash-skill preset show frontend
stash-skill preset remove frontend --skill css-helper   # or, with no flags, the whole preset
stash-skill preset install frontend --to ~/.claude/skills
```

Members must already be saved (`stash-skill my-skill`, `import-settings`);
`preset add` refuses any name the library does not know.

`preset install --to DIR` installs every member, checking **all of them before
anything is written**: every member is resolved against the catalog, and every
destination is checked for conflicts. If one member is missing, the command
lists every missing member and installs nothing. Add `--dry-run` to see the
same checks and every destination (marked when it would be replaced) without
writing anything or recording the install.

- Skills are copied to `DIR/<name>/` (executable bits preserved). `DIR` is
  whatever you pass — `~/.claude/skills`, `~/.agents/skills`, a project's
  `.agents/skills`, … An existing `DIR/<name>` is refused unless `--force`.
- Settings are copied back to the live path they were recorded from
  (`install_to`), creating parent directories. A settings file that came from
  that very path refreshes in place; anything else already at that path — a
  foreign file, a symlink, or a directory — is refused unless `--force`.

`--force` replaces whatever already exists at every destination (skill
directories, live settings files, symlinks and directories alike).

Preset definitions and their install records live together in
`catalog.json` (paths tilde-abbreviated, like every recorded path), so
`preset list` tells you where each preset is installed and which project or
agent directory it landed in. Re-installing to the same location replaces
that record instead of duplicating it. If a settings write fails after skills
were installed, the ledger records what actually landed and the command exits
non-zero.

## Manage the library

```sh
stash-skill list                  # saved skills and settings with install locations
stash-skill list zebra            # name match, or text inside a saved SKILL.md
stash-skill list --kind setting --json
stash-skill show my-skill         # the catalog record and SKILL.md (or the saved JSON)
stash-skill remove my-skill       # asks first; installed copies are not touched
```

- `list` shows skills and settings in two groups. A query hides the groups it
  found nothing in; settings match on name only, so saved config content is
  never echoed by a search.
- `show` prints the record (saved path, source, install location) and the
  content. A name saved as both a skill and a setting needs `--kind skill` or
  `--kind setting`.
- `remove` asks for confirmation (`--yes` skips it, `--dry-run` only shows
  what would happen). It refuses while a preset still references the item;
  remove it from the preset first or pass `--force`. It deletes only inside
  the library directory, never follows a symlink, and leaves installed copies
  alone. If the saved files are already gone, it still cleans the catalog
  entry.

## Shell completion

```sh
# bash, in ~/.bashrc
eval "$(stash-skill completion bash)"

# zsh, in ~/.zshrc after compinit
source <(stash-skill completion zsh)
```

Completes subcommands, `preset` commands, the common options, `--kind`
values and directory arguments. The script is printed once and cached by your
shell config, so it never slows startup down beyond the shell parsing it.

## Check the library

```sh
stash-skill doctor          # a readable report
stash-skill doctor --json   # the same report for agents
```

Read-only checks of the library and this installation, each line marked
`ok:`, `info:`, `warn:` or `error:`:

- saved skills: files present, `SKILL.md` there, not a symlink, inside the library
- saved settings: file present and valid JSON, private permissions
- duplicate names in the catalog, and a name saved as both a skill and a setting
- presets that reference a member the catalog no longer has, or whose recorded
  install is gone
- library permissions (group/other readable files or directories)
- the `~/.local/bin/stash-skill` symlink, if any, and whether it points at a real launcher
- the tool's checkout: uncommitted changes, or commits behind the already-fetched upstream (suggests `stash-skill update`; nothing is fetched)

The exit code is 1 when there is at least one error, 0 otherwise. It fixes
nothing; it only reports.

## Update

The installed command is a symlink to the launcher in a git checkout, so
updating means fast-forwarding that checkout:

```sh
stash-skill update --check        # is an update available?
stash-skill update                # fast-forward to the upstream branch
stash-skill update --branch main   # fast-forward to origin/main instead
```

`--branch NAME` compares with, and fast-forwards to, `origin/NAME` instead of
the current branch's upstream. That is handy after a pull request merged and
your feature branch no longer has an upstream: `update --branch main` moves it
to main's tip when it is clean and strictly behind. It never switches branches,
and an unknown name is refused with the remote branches it knows.

`update` fetches, and only when the branch is behind its upstream, the
worktree is clean and the branch has no local commits does it run
`git pull --ff-only`. Otherwise it changes nothing and prints why (dirty
worktree, diverged branch, no upstream, detached HEAD), with the command you
can run yourself. It never switches branches, stashes, resets or discards
anything.

On an interactive terminal, the launcher also checks for updates at most once
a day (cached in `${XDG_CACHE_HOME:-~/.cache}/skill-stash/update-check.json`,
5 second timeout, silent when offline) and prints one line when your checkout
is behind. Set `SKILL_STASH_UPDATE_CHECK=off` to disable that check.

## Set up agent roles for a project

```sh
stash-skill setup ~/repos/my-app            # profile, then models, then install
stash-skill setup . --models                # later: change only the models
stash-skill setup . --detect                # print the profile and models as JSON
```

Setup runs in three steps:

1. **Profile.** It detects what it can and offers it as the default: project
   name, rules file (`AGENTS.md` or `CLAUDE.md`), main branch, branch naming
   (from the prefixes your branches already use), commit style (from recent
   history), checks to run (from `package.json`, a `Makefile`, `Cargo.toml`,
   `go.mod`, `pyproject.toml` or a `tests/` folder), and safety rules. Press
   Enter to keep a value or type a new one.
2. **Models.** It asks for a `provider/model` (optionally `#variant`) for each
   role. When `opencode models` works, type `?word` to search that list and a
   number to pick; a model the list does not know needs confirming.
3. **Install.** It lists what it will write and asks before writing:

```
.agents/setup.json                 the profile and each role's model
.agents/routing.md                 routing rules, profile and role table
.opencode/agents/<role>.md         one agent per role, on its model
.opencode/commands/agent-setup.md  /agent-setup, to adjust it from a chat
.opencode/opencode.json            routing.md added to instructions; default_agent
                                   set to orchestrator if not already set (merged)
CLAUDE.md                          an @.agents/routing.md import line (merged;
                                   --no-claude to skip)
```

The roles and what they may do:

| Role | Agent | May edit files | May change Git state |
|---|---|---|---|
| Orchestrator | `orchestrator` | no (by instruction) | no |
| Planner | `planner` | plan notes only | no |
| Builder | `build` | yes | no |
| Reviewer, Deep reviewer | `reviewer`, `deep-reviewer` | no | no |
| File assistant | `file-assistant` | `.md`/`.txt` docs only | no |
| Git worker | `git-worker` | no | yes, asking you before every branch, stage, commit, push and `gh pr create` |

The workflow in `routing.md` is planner → your approval → builder → reviewer →
Git worker. The Git worker never force-pushes, amends, resets, rebases,
cleans or deletes branches; it stages only the files it is given and refuses
`git add -A`/`.`.

Edit the generated files for the project as you like. Afterwards:

- `--models` changes only the model choices: the role table between the
  `<!-- roles:start -->` and `<!-- roles:end -->` markers in `routing.md`,
  each agent's `model:` line, and `setup.json`. Your other edits stay.
- `--roles-only` adds a role that is in `roles.json` but not in this project's
  setup yet: it asks for that role's model (or takes `--model ROLE=MODEL`),
  writes its agent file, and extends the role table. Existing agents and models
  are untouched. It works with `--global` too.
- Rerunning the full setup refuses to replace generated files that differ
  from what it would write, and writes nothing; `--force` replaces them.
- `--save NAME` stores the profile and models in `<library>/setups/NAME.json`
  (with an entry in `catalog.json`), and `--from NAME` starts from a stored
  one, for example `stash-skill setup ~/other --from my-stack`. `--from` only
  seeds the values (`--set` and `--model` still win), then the usual setup
  runs: files are re-rendered from the current templates, so a saved setup
  never restores stale agents. An existing name needs `--force` to be
  overwritten.

For scripts and agents, `--yes` skips every question; each role then needs a
model from `--model ROLE=MODEL` or an earlier `setup.json`, and `--set
KEY=VALUE` sets profile values (`project_name`, `rules_file`, `main_branch`,
`branch_convention`, `commit_convention`, `check_commands`, `safety_rules`):

```sh
stash-skill setup . --yes --set check_commands='`make test`' \
  --model orchestrator=anthropic/claude-opus-5-5 --model build=provider/model#high ...
```

The templates live in `templates/` in this checkout. To use your own, put a
file at the same relative path under `<library>/templates/` (for example
`~/.local/share/skill-stash/templates/routing.md`); it replaces the built-in
one. Templates use `{{PLACEHOLDER}}` names: the profile keys in upper case,
`ROLE_TABLE`, `GIT_READ_ONLY_PERMISSIONS`, `ROUTING_INTRO`, and in agent templates `ROLE_ID`,
`ROLE_TITLE`, `ROLE_PURPOSE` and `ROLE_MODEL`. An unknown placeholder is
refused. `templates/roles.json` lists the roles and which template each uses.

The permission rules in the agent templates use OpenCode's agent permission
format. They are a safety net, not a sandbox: review them for your setup.

## Install the agent setup globally

```sh
stash-skill setup --global              # profile, models, then install
stash-skill setup --global --models     # later: change only the models
stash-skill setup --global --detect     # print the profile and models as JSON
```

`--global` (no project directory) installs the team once for every project:

- The same generated files live in
  `${XDG_CONFIG_HOME:-~/.config}/opencode/agent-setup`, so `--models` keeps
  working there.
- They are installed as `agents/<role>.md`, `commands/agent-setup.md` and
  `routing.md` in `${XDG_CONFIG_HOME:-~/.config}/opencode`.
- `routing.md` is added to `instructions` in that directory's
  `opencode.json`. Everything else in the config is kept; `default_agent`
  becomes `orchestrator` only when it is unset.
- No `CLAUDE.md` is written, and the profile values default to neutral ones
  ("this project", the repository's default branch, the project's own
  checks).

## Limits of credential scanning

Both commands refuse content that looks like it contains a credential. This is
**best-effort, not a guarantee**:

- Skill files (any type): refused if they contain a private-key header or a
  token that looks like an OpenAI/Anthropic-style `sk-…`, GitHub (`ghp_`,
  `gho_`, `ghu_`, `ghs_`, `github_pat_`), Slack (`xox…`), Google (`AIza…`) or
  AWS (`AKIA…`) key.
- JSON files (settings, and `.json` inside skills): additionally refused if a
  field whose name contains `api key`, `access key`, `auth`, `credential`,
  `password`, `private key`, `secret` or `token` holds a non-empty value.
  References such as `${MY_KEY}`, `$MY_KEY` or `{env:MY_KEY}` are allowed.
  That match is broad and will have false positives (for example `author` or
  `max_tokens`); such files are refused and not copied.
- It will **miss** credentials in other shapes: passwords in prose or
  non-JSON config, keys from other providers, encoded or split secrets,
  connection strings, and secrets inside binary files.

Always review what was saved, especially before putting the library in a
shared location or a Git repository. Treat the library as private data.

## Tests

```sh
python3 -B -m unittest discover -s tests -v
for f in stash-skill install-stash-skill; do sh -n "$f"; done   # shell syntax check
```

Tests run against temporary `HOME` and `XDG_DATA_HOME` directories and never
touch your real home, data, or `~/.local/bin`. Use `python3 -B` (as above) so
Python does not write `__pycache__` into the checkout (the plain
`python3 -m unittest discover -s tests -v` also passes; it only leaves ignored
bytecode under `tests/`). A hygiene test fails if bytecode appears anywhere
else in the project. The launcher and scripts already avoid writing bytecode
themselves.

## Layout

```
stash-skill            launcher (resolves symlinks; dispatches subcommands)
install-stash-skill    installer / uninstaller
scripts/save-skill.py  skill saving
scripts/import-settings.py  settings saving
scripts/preset.py      preset management and installation
scripts/setup.py       agent role setup for a project
scripts/library.py     list, show and remove saved items
scripts/doctor.py      read-only library and installation checks
scripts/update.py      fast-forward self-update and the cached update notice
scripts/stash_common.py     shared scanning, catalog and path helpers
templates/             role templates setup renders (routing, agents, command)
tests/                 unittest suite
```

## License

MIT. See [LICENSE](LICENSE).
