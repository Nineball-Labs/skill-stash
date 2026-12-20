---
description: Set up or adjust this project's agent roles and the model each role runs on
---

Help me set up this project's agent roles with `stash-skill setup`. Request:
$ARGUMENTS

1. Run `stash-skill setup . --detect` and show me the detected project profile
   and the current model for each role, as a short table.
2. Ask me which profile values to change (project name, rules file, main
   branch, branch naming, commit messages, checks to run, safety rules). If
   this project is already set up and I only want to change models, skip this.
3. Run `opencode models` and help me pick a model for each role (a strong
   model for the Orchestrator, Planner, Reviewer and Deep reviewer, cheaper
   ones for the File assistant and Git worker are a good start). Ask; do not
   choose for me.
4. Show me the full command you will run and wait for my go-ahead. Then run
   it non-interactively, for example:
   - first setup: `stash-skill setup . --yes --set check_commands="..." --model build=provider/model ...`
   - models only: `stash-skill setup . --models --yes --model reviewer=provider/model`
   If it refuses because files already exist, tell me which ones and ask
   before adding `--force`.
5. Report the files it wrote and remind me to restart OpenCode so the new
   agents load.

For a machine-wide install instead of one project, add `--global` and omit the
directory: `stash-skill setup --global` installs the team into
`~/.config/opencode` (agents, `/agent-setup`, routing, and the instructions
entry in `opencode.json`).
