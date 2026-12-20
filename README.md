# skill-stash

`stash-skill` saves copies of AI agent **skills** (directories containing a
`SKILL.md`) and **settings files** (JSON) into a library directory of your
choice, keeping a `catalog.json` that records where each item came from and
where to reinstall it. **Presets** group saved items under a name and install
them back with one command. **Setup** prepares a project for a team of agent
roles (orchestrator, planner, builder, reviewers, file assistant, Git worker):
it asks for the project profile and each role's model, then writes the routing
rules, one agent per role, and the config that loads them.

This repository contains only the tool: it ships no skills or settings. The
only bundled content is the generic role templates `setup` renders, which you
can replace with your own.

## Prerequisites

- Linux with a POSIX `sh`
- `python3` on your `PATH` (developed with Python 3.14; standard library only)

## Install

From a checkout of this repository:

```sh
./install-stash-skill
```

This creates a symlink `~/.local/bin/stash-skill` pointing at the launcher in
this checkout, so keep the checkout where it is, and make sure
`~/.local/bin` is on your `PATH` (the installer tells you if it is not).

It is safe to re-run: it creates the bin directory if needed and only ever
creates a symlink named `stash-skill`, refusing to replace any existing file or
symlink it did not create.
`--bin-dir DIR` installs elsewhere; `--uninstall` removes only our symlink. You
can also skip installing and run `./stash-skill` directly; the launcher finds
its own location, including through a symlink.

## Interactive mode

On a terminal, `stash-skill` with no arguments (or only `--library-dir DIR`,
`--library-dir=DIR` and/or `--no-color`) opens a menu instead of the plain CLI:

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

Keys: arrows move, space toggles a checkbox (in multi-select lists), Enter
confirms, Esc backs out of a step or flow (from the top menu it quits with
`Bye`; at a missing-argument prompt it reprints the usage error and exits 2),
Ctrl-C cancels with 130.

Missing required input is prompted for on a terminal too (`stash-skill preset`
asks which preset command to run, for example); invalid input still prints the
normal error and exits 2. Only argparse's missing-argument error is replaced.

The menu and prompts need a real terminal. With input or output redirected, in
a pipe, or `TERM` unset or `dumb`, every command behaves exactly as before, so
scripts and `--json` are unaffected. Colors are off for `NO_COLOR`,
`--no-color`, `TERM` unset or `dumb`, or non-terminal output; glyphs fall back
to ASCII when the encoding cannot show them.

## Where saved content goes

By default everything is stored under the XDG data directory:

```
${XDG_DATA_HOME:-~/.local/share}/skill-stash/
├── catalog.json           saved items, presets, install records, saved setups
├── skills/<name>/...      saved skills
├── config/<name>.json     saved settings files
├── setups/<name>.json     setups saved with `setup --save`
└── templates/             your role template overrides (optional)
```

An empty or non-absolute `XDG_DATA_HOME` is ignored, as the XDG spec says.
Every command that touches the library (`stash-skill` saving, `sync`,
`import-settings`, the `preset` subcommands, `list`, `show`, `remove`,
`doctor`, `setup`) accepts `--library-dir DIR`, e.g. for a private Git
repository you manage yourself. Everything it saves there is a private file
(0600, or 0700 when executable). No command writes to the checkout unless you
point it there; `update` is the only one that changes it, by fast-forwarding
Git.

## Save a skill

Pass the path to a skill directory:

```sh
stash-skill ~/some/place/my-skill
stash-skill ./my-skill --library-dir ~/backups/ai
stash-skill ./my-skill --source https://example.com/owner/repo --install-to '~/.claude/skills/my-skill'
```

Or pass just the name of an installed skill. It is looked up in every
`--search-dir DIR` (a folder containing skill folders) and then in the usual
locations under both the current and home directories: `.agents/skills`,
`.claude/skills`, `.opencode/skills`, `.config/opencode/skills`, `skills`. If
several installs match, the newest `SKILL.md` wins.

```sh
stash-skill my-skill --search-dir ~/work/shared-skills --search-dir ~/other
```

Behavior:

- Copied to `<library>/skills/<name>/` (the directory name, lowercased and
  filesystem-safe) and recorded with its source (`--source`, else a Skills CLI
  lockfile, else "not recorded by installer") and install location
  (`--install-to`, default where it was found).
- Never overwrites: an already saved skill stops the command.
- Symlinks inside a skill are refused rather than followed.
- These names are skipped and reported: `.git`, `backups`, `cache`,
  `node_modules`, `sessions`, `telemetry`, and credential-looking names
  (matched case-insensitively):
  - `.env`, `.env.<anything>`, and `auth.json`
  - `credential`/`credentials`, optionally with a leading `.` and/or `.<extension>`
  - `secret`/`secrets`, optionally with a `.<extension>`
  - `token`/`tokens`, optionally followed by `.json`
  - anything ending in `.key`, `.pem`, `.p12` or `.pfx`
- The copy is staged and moved into place, so a refused skill saves nothing.

## Save every installed skill at once

```sh
stash-skill sync --dry-run            # list what would be saved
stash-skill sync                      # ask once, then save
stash-skill sync --yes                # no question
stash-skill sync --search-dir ~/team-skills
```

`sync` scans the same locations as a name lookup (plus `--search-dir`), keeps
the newest `SKILL.md` per name, and skips names already in the library. Each
new skill gets the normal save checks (credential scan, symlink refusal,
staging), with its found location as the install location. One refused skill is
reported and the rest are still saved; the exit code is 1 when any failed.

## Save settings files

Name the JSON files you want to keep:

```sh
stash-skill import-settings ~/.claude/settings.json
stash-skill import-settings ~/.config/opencode/opencode.json --name opencode-global
```

Each is saved as `<library>/config/<name>.json` (name from the file name, or
`--name` for a single file) and recorded in `catalog.json`. All files are
checked before any is written. Re-running with the same file refreshes it;
replacing one saved from a *different* source needs `--force`. Settings are
only copied: live config files are never modified or installed. Pass the real
path, not a symlink.

## Presets

A preset is a named selection of already-saved skills and settings files,
referenced by name, so the library stays the source of truth and re-saving a
member never makes it stale.

```sh
stash-skill preset add frontend my-skill css-helper --settings claude-global
stash-skill preset list
stash-skill preset show frontend
stash-skill preset remove frontend --skill css-helper   # or, with no flags, the whole preset
stash-skill preset install frontend --to ~/.claude/skills
```

Members must already be saved (`stash-skill my-skill`, `import-settings`);
`preset add` refuses names the library does not know.

`preset install --to DIR` installs every member, checking **all of them before
anything is written**: each member is resolved against the catalog and each
destination checked for conflicts. If one is missing it lists every missing
member and installs nothing. `--dry-run` runs the same checks and shows every
destination (marked when it would be replaced), without writing or recording
the install.

- Skills go to `DIR/<name>/` (executable bits preserved); an existing
  `DIR/<name>` is refused unless `--force`.
- Settings go back to their recorded live path (`install_to`), creating parent
  directories. A file saved from that path refreshes in place; anything else
  there (foreign file, symlink, directory) needs `--force`.

`--force` replaces whatever exists at every destination (skill directories,
live settings files, symlinks and directories alike).

Presets and install records live in `catalog.json`, with paths stored
tilde-abbreviated where they can be, so `list` and `preset list` normally show
`~/...`; re-installing to the same location replaces that record. If a settings
write fails after skills were installed, the ledger records what landed and the
exit code is non-zero.

## Manage the library

```sh
stash-skill list                  # saved skills and settings with install locations
stash-skill list zebra            # name match, or text inside a saved SKILL.md
stash-skill list --kind setting --json
stash-skill show my-skill         # the catalog record and SKILL.md (or the saved JSON)
stash-skill remove my-skill       # asks first; installed copies are not touched
```

- `list` groups skills and settings; a query hides the groups it found nothing
  in. Settings match on name only, so saved config content is never echoed.
- `show` prints the record (saved path, source, install location) and the
  content. A name saved as both kinds needs `--kind skill` or `--kind setting`.
- `remove` asks for confirmation (`--yes` skips it, `--dry-run` only shows what
  would happen). It refuses while a preset references the item; remove it from
  the preset first or pass `--force`. It deletes only inside the library, never
  follows a symlink, and leaves installed copies alone. If the saved files are
  already gone, it still cleans the catalog entry.

## Reserved subcommands

The launcher reserves `import-settings`, `preset`, `setup`, `update`, `list`,
`show`, `remove`, `doctor`, `sync` and `completion`. (`tui` is an ordinary skill
name now: the old curses TUI is gone.) For a skill folder literally named one of
those, call `scripts/save-skill.py` directly or pass its path, e.g. `./preset`.

## Shell completion

```sh
# bash, in ~/.bashrc
eval "$(stash-skill completion bash)"
```

```zsh
# zsh, in ~/.zshrc after compinit
source <(stash-skill completion zsh)
```

Completes subcommands, `preset` commands, the common options, `--kind` values
and directory arguments. The script is plain shell printed on demand; to avoid
running Python at every shell startup, write it to a file once and source that.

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
- presets that reference a missing member, or whose recorded install is gone
- library permissions (group/other readable files or directories)
- the `~/.local/bin/stash-skill` symlink (if any) and whether it points at a
  real launcher; the checkout's uncommitted changes or commits behind the
  already-fetched upstream (suggests `stash-skill update`; nothing is fetched)

Exit code 1 when there is at least one error, 0 otherwise. It fixes nothing.

## Update

The installed command is a symlink to the launcher in a git checkout, so
updating means fast-forwarding that checkout:

```sh
stash-skill update --check        # is an update available?
stash-skill update                # fast-forward to the upstream branch
stash-skill update --branch main   # fast-forward to origin/main instead
```

`--branch NAME` compares with and fast-forwards to `origin/NAME` (or your
upstream's remote) instead of the branch's upstream: handy after a merged PR
left your feature branch without an upstream. It moves to the named branch's
tip when clean and strictly behind; unknown names are refused with the remote
branches it knows.

`update` fetches, then fast-forwards (`git pull --ff-only`, or a `--ff-only`
merge for `--branch`) only when behind, clean and with no local commits. Else
it prints why (dirty worktree, diverged branch, no upstream, detached HEAD)
and what you can run yourself. It never switches branches, stashes, resets or
discards anything.

On an interactive terminal the launcher also checks at most once a day (hourly
after a failed fetch), caching in
`${XDG_CACHE_HOME:-~/.cache}/skill-stash/update-check.json` with a 5 second
timeout and silent when offline; it prints one line when behind.
`SKILL_STASH_UPDATE_CHECK=off` disables it.

## Set up agent roles for a project

```sh
stash-skill setup ~/repos/my-app            # profile, then models, then install
stash-skill setup . --models                # later: change only the models
stash-skill setup . --detect                # print the profile and models as JSON
```

Setup runs in three steps:

1. **Profile.** Detected values are offered as defaults: project name, rules
   file (`AGENTS.md`/`CLAUDE.md`), main branch, branch naming, commit style,
   checks (from `package.json`, `Makefile`, `Cargo.toml`, `go.mod`,
   `pyproject.toml` or `tests/`), and safety rules. Enter keeps a value.
2. **Models.** One `provider/model` (optionally `#variant`) per role. When
   `opencode models` works, `?word` searches it and a number picks; a model it
   does not list needs confirming.
3. **Install.** It lists what it will write and asks before writing:
   `.agents/setup.json` (profile and models), `.agents/routing.md` (routing
   rules, profile, role table), `.opencode/agents/<role>.md` (one per role),
   `.opencode/commands/agent-setup.md` (`/agent-setup`), a merge into
   `.opencode/opencode.json` (adds `routing.md` to `instructions`, sets
   `default_agent` to orchestrator only if unset), and an `@.agents/routing.md`
   import line in `CLAUDE.md` (merged; `--no-claude` skips it).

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
Git worker. The Git worker never force-pushes, amends, resets, rebases, cleans
or deletes branches; it stages only the files it is given and refuses
`git add -A`/`.`.

Edit the generated files as you like. Afterwards:

- `--models` rewrites only the role table between the `<!-- roles:start -->`
  and `<!-- roles:end -->` markers in `routing.md`, each agent's `model:` line,
  and `setup.json`; your other edits stay. A missing agent file or `routing.md`
  is recreated from the template.
- `--roles-only` adds a role from `roles.json` that this project lacks, asking
  for its model (or taking `--model ROLE=MODEL`) and extending the role table.
  Existing agents and models are untouched; it works with `--global` too.
- Rerunning the full setup refuses to replace differing generated files and
  writes nothing; `--force` replaces them.
- `--save NAME` stores the profile and models in `<library>/setups/NAME.json`
  (with a catalog entry); `--from NAME` starts from one, e.g.
  `stash-skill setup ~/other --from my-stack`. `--from` only seeds values
  (`--set`/`--model` still win), then the usual setup re-renders from the
  current templates, so it never restores stale agents. An existing name needs
  `--force`.

For scripts and agents, `--yes` skips every question; each role then needs a
model from `--model ROLE=MODEL` or an earlier `setup.json`. `--set KEY=VALUE`
sets profile values (`project_name`, `rules_file`, `main_branch`,
`branch_convention`, `commit_convention`, `check_commands`, `safety_rules`):

```sh
stash-skill setup . --yes --set check_commands='`make test`' \
  --model build=provider/model#high --model reviewer=provider/model
```

(one `--model` per role you set; roles not named take their model from the
existing `setup.json`).

The templates live in `templates/`. A file at the same relative path under
`<library>/templates/` replaces the built-in one. Placeholders are `{{NAME}}`:
profile keys in upper case, `ROLE_TABLE`, `GIT_READ_ONLY_PERMISSIONS`,
`ROUTING_INTRO`, and agent templates also get `ROLE_ID`, `ROLE_TITLE`,
`ROLE_PURPOSE`, `ROLE_MODEL`; an unknown one is refused.
`templates/roles.json` lists the roles and their templates.

The permission rules use OpenCode's agent format. They are a safety net, not a
sandbox: review them for your setup.

### Install the agent setup globally

`stash-skill setup --global` (no project directory) installs the team once for
every project; `--models`, `--roles-only` and `--detect` work the same. Files
are generated in `${XDG_CONFIG_HOME:-~/.config}/opencode/agent-setup` and
installed as `agents/<role>.md`, `commands/agent-setup.md` and `routing.md`
in `${XDG_CONFIG_HOME:-~/.config}/opencode`, with `routing.md` added to
`instructions` in its `opencode.json` (the rest kept, `default_agent` set to
`orchestrator` only when unset). No `CLAUDE.md` is written, and the profile
defaults to neutral values ("this project", its default branch, its own
checks).

## Limits of credential scanning

`stash-skill` (saving a skill), `sync` and `import-settings` refuse content
that looks like it contains a credential. This is **best-effort, not a
guarantee**:

- Skill files (any type): refused for a private-key header or a token that
  looks like an OpenAI/Anthropic `sk-…`, GitHub (`ghp_`, `gho_`, `ghu_`,
  `ghs_`, `github_pat_`), Slack (`xox…`), Google (`AIza…`) or AWS (`AKIA…`) key.
- JSON files (settings, and `.json` inside skills): also refused if a field
  whose name contains `api key`, `access key`, `auth`, `credential`,
  `password`, `private key`, `secret` or `token` holds a non-empty value.
  References like `${MY_KEY}`, `$MY_KEY` or `{env:MY_KEY}` are allowed. The
  match is broad and will have false positives (`author`, `max_tokens`).
- It will **miss** credentials in other shapes: passwords in prose or non-JSON
  config, keys from other providers, encoded or split secrets, connection
  strings, and secrets inside binary files.

Always review what was saved, especially before sharing the library or putting
it in a Git repository. Treat it as private data.

## Tests

```sh
python3 -B -m unittest discover -s tests -v
for f in stash-skill install-stash-skill; do sh -n "$f"; done   # shell syntax check
```

Tests use temporary `HOME`/`XDG_DATA_HOME` and never touch your real home,
data or `~/.local/bin`. `python3 -B` keeps `__pycache__` out of the checkout
(the plain form also passes, leaving ignored bytecode under `tests/`); a
hygiene test fails if bytecode appears elsewhere.

## Layout

```
stash-skill            launcher (menu on a terminal; dispatches subcommands)
install-stash-skill    installer / uninstaller
scripts/               the Python implementation: one module per command,
                       shared helpers, and the interactive entry point,
                       prompt toolkit and flows
templates/             role templates setup renders (routing, agents, command)
tests/                 unittest suite
```

## License

MIT. See [LICENSE](LICENSE).
