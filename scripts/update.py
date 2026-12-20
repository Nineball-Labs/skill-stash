#!/usr/bin/env python3
"""Check for and install updates of the stash-skill checkout (Git fast-forward only).

The tool runs from a git checkout (the installed command is a symlink to its
launcher), so updating means fast-forwarding that checkout to its upstream.

  update --check    report whether the checkout is behind; change nothing
  update            fast-forward the checkout to its upstream if it is behind
  update --branch NAME
                    fast-forward to origin/NAME instead (for a merged branch)
  update --notify   (used by the launcher) print one cached "update available"
                    line at most once a day on an interactive terminal

It never switches branches, stashes, resets or discards anything: a dirty
worktree, a diverged branch, or a branch with no upstream is reported and left
alone. Set SKILL_STASH_UPDATE_CHECK=off to disable the automatic check.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402
from stash_results import Line  # noqa: E402

CHECK_INTERVAL = 24 * 60 * 60
FAILURE_INTERVAL = 60 * 60
FETCH_TIMEOUT = 5
PULL_TIMEOUT = 60
NOTICE_PREFIX = "skill-stash:"
DISABLE_VARIABLE = "SKILL_STASH_UPDATE_CHECK"


def checkout_root() -> Path:
    """The checkout this tool runs from (SKILL_STASH_ROOT is for tests)."""
    override = os.environ.get("SKILL_STASH_ROOT")
    if override:
        return Path(os.path.abspath(Path(override).expanduser()))
    return Path(__file__).resolve().parents[1]


def git(root: Path, *args: str, timeout: float | None = None) -> subprocess.CompletedProcess | None:
    """Run git in root without ever prompting; None when git failed to run."""
    env = dict(os.environ)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/bin/true", GIT_SSH_COMMAND="ssh -o BatchMode=yes")
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def output(root: Path, *args: str) -> str | None:
    done = git(root, *args)
    if done is None or done.returncode != 0:
        return None
    return done.stdout.strip()


def is_checkout(root: Path) -> bool:
    """True when root itself is the top of a git work tree (not a folder inside one)."""
    top = output(root, "rev-parse", "--show-toplevel")
    try:
        return top is not None and Path(top).resolve() == root.resolve()
    except OSError:
        return False


def default_target(root: Path) -> str | None:
    """origin's default branch, or origin/main / origin/master when it is unset."""
    ref = output(root, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    if ref:
        return ref
    for name in ("origin/main", "origin/master"):
        if output(root, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}") is not None:
            return name
    return None


def named_target(root: Path, name: str, upstream: str | None) -> str:
    """origin/NAME (or remote/NAME), accepting a name already written as remote/branch."""
    remotes = (output(root, "remote") or "").split()
    if any(name.startswith(f"{remote}/") for remote in remotes):
        return name
    remote = upstream.split("/", 1)[0] if upstream and "/" in upstream else "origin"
    return f"{remote}/{name}"


def assess(root: Path, branch: str | None = None) -> dict:
    """Compare the current branch with its upstream, a named branch, or origin's default."""
    current = output(root, "symbolic-ref", "--short", "-q", "HEAD")
    upstream = None
    if current:
        upstream = output(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    target = named_target(root, branch, upstream) if branch else upstream or default_target(root)
    has_target = target is not None and output(
        root, "rev-parse", "--verify", "--quiet", f"{target}^{{commit}}"
    ) is not None
    behind = ahead = 0
    if current and has_target:
        counts = output(root, "rev-list", "--left-right", "--count", f"HEAD...{target}")
        if counts:
            ahead, behind = (int(value) for value in counts.split())
    return {
        "branch": current,
        "upstream": upstream,
        "requested": branch,
        "explicit": branch is not None,
        "target": target if has_target else None,
        "behind": behind,
        "ahead": ahead,
    }


def fetch(root: Path, timeout: float = FETCH_TIMEOUT) -> bool:
    """Fetch the branch's remote (or origin) without prompting; False on any failure."""
    remotes = (output(root, "remote") or "").split()
    if not remotes:
        return False
    branch = output(root, "symbolic-ref", "--short", "-q", "HEAD")
    remote = output(root, "config", f"branch.{branch}.remote") if branch else None
    if remote not in remotes:
        remote = "origin" if "origin" in remotes else remotes[0]
    done = git(root, "fetch", "--quiet", remote, timeout=timeout)
    return done is not None and done.returncode == 0


def summarize(state: dict) -> str:
    """One short sentence about the state, or '' when there is nothing to say."""
    branch, target = state["branch"], state["target"]
    behind, ahead = state["behind"], state["ahead"]
    if target is None or behind == 0:
        return ""
    if state.get("explicit"):
        if ahead:
            return f"branch {branch} is {behind} commit(s) behind and {ahead} ahead of {target}; it will not be updated automatically."
        return f"{behind} commit(s) behind {target} on branch {branch}; run 'stash-skill update --branch {state['requested']}'."
    if state["upstream"] is None:
        return f"{target} has {behind} commit(s) you do not have (branch {branch} has no upstream)."
    if ahead:
        return f"branch {branch} is {behind} commit(s) behind and {ahead} ahead of {target}; it will not be updated automatically."
    return f"{behind} commit(s) behind {target} on branch {branch}; run 'stash-skill update'."


# ---- the cached notice the launcher runs before every command -------------


def cache_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME", "")
    root = Path(base) if base and os.path.isabs(base) else Path.home() / ".cache"
    return root / common.APP_NAME / "update-check.json"


def read_cache(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return {}
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("checked_at"), (int, float))
        or not isinstance(data.get("ok"), bool)
        or not isinstance(data.get("message"), str)
    ):
        return {}
    return data


def write_cache(path: Path, checked_at: float, ok: bool, message: str) -> None:
    try:
        common.write_private_file(
            path, json.dumps({"checked_at": checked_at, "ok": ok, "message": message}).encode()
        )
    except OSError:
        pass


def notify() -> None:
    """Print the update notice, checking the remote at most once a day."""
    if os.environ.get(DISABLE_VARIABLE) == "off":
        return
    if not sys.stderr.isatty() and os.environ.get(DISABLE_VARIABLE) != "always":
        return
    path = cache_path()
    cache = read_cache(path)
    if cache and time.time() - cache["checked_at"] < (CHECK_INTERVAL if cache["ok"] else FAILURE_INTERVAL):
        message = cache["message"]
    else:
        root = checkout_root()
        message = ""
        if is_checkout(root) and fetch(root):
            message = summarize(assess(root))
            write_cache(path, time.time(), True, message)
        else:
            write_cache(path, time.time(), False, "")
    if message:
        print(f"{NOTICE_PREFIX} {message}", file=sys.stderr)


# ---- explicit check and update --------------------------------------------


def state_lines(state: dict) -> list[Line]:
    """The report about the current state, as stdout lines."""
    message = summarize(state)
    if message:
        return [Line("ok", f"{NOTICE_PREFIX} {message}")]
    extra = f" ({state['ahead']} commit(s) ahead)" if state["ahead"] else ""
    return [Line("ok", f"{NOTICE_PREFIX} up to date: branch {state['branch']} at {state['target']}{extra}.")]


def remote_branches(root: Path) -> list[str]:
    """Every remote-tracking branch, for the "no remote branch" hint."""
    return (output(root, "for-each-ref", "--format=%(refname:short)", "refs/remotes") or "").splitlines()


def check_lines(root: Path, branch: str | None = None) -> tuple[int, list[Line]]:
    """Report whether an update is available; change nothing but remote refs."""
    if not is_checkout(root):
        return 0, [Line("ok", f"{NOTICE_PREFIX} {root} is not a git checkout; there is nothing to update.")]
    fetch(root, timeout=30)
    state = assess(root, branch)
    if state["branch"] is None:
        return 1, [Line("warn", f"{NOTICE_PREFIX} the checkout is on a detached HEAD; switch to a branch first.")]
    if state["target"] is None:
        if state["explicit"]:
            return 1, [
                Line(
                    "ok",
                    f"{NOTICE_PREFIX} no remote branch {branch!r}; known: "
                    f"{', '.join(remote_branches(root)) or 'none'}.",
                )
            ]
        return 0, [
            Line(
                "ok",
                f"{NOTICE_PREFIX} branch {state['branch']} has no upstream and there is no origin default branch.",
            )
        ]
    lines = state_lines(state)
    if state["upstream"] is None and state["behind"] and not state["explicit"]:
        lines.append(
            Line(
                "ok",
                f"  To update: git -C {root} switch {state['target'].split('/', 1)[-1]} && git -C {root} pull --ff-only",
            )
        )
    return 0, lines


def apply_lines(root: Path, branch: str | None = None) -> tuple[int, list[Line]]:
    """Fast-forward the checkout to its upstream or a named branch when that is safe."""
    if not is_checkout(root):
        return 0, [Line("ok", f"{NOTICE_PREFIX} {root} is not a git checkout; there is nothing to update.")]
    fetch(root, timeout=30)
    state = assess(root, branch)
    if state["branch"] is None:
        return 1, [Line("warn", f"{NOTICE_PREFIX} the checkout is on a detached HEAD; switch to a branch first.")]
    if state["target"] is None:
        if state["explicit"]:
            return 1, [
                Line(
                    "ok",
                    f"{NOTICE_PREFIX} no remote branch {branch!r}; known: "
                    f"{', '.join(remote_branches(root)) or 'none'}.",
                )
            ]
        return 0, [
            Line(
                "ok",
                f"{NOTICE_PREFIX} branch {state['branch']} has no upstream and there is no origin default branch.",
            )
        ]
    if state["behind"] == 0:
        return 0, state_lines(state) + [Line("ok", f"{NOTICE_PREFIX} nothing to update.")]
    lines = state_lines(state)
    if state["upstream"] is None and not state["explicit"]:
        lines.append(
            Line(
                "ok",
                f"{NOTICE_PREFIX} branch {state['branch']} has no upstream to pull from; not changing it.",
            )
        )
        lines.append(
            Line(
                "ok",
                f"  Suggested: git -C {root} switch {state['target'].split('/', 1)[-1]} && git -C {root} pull --ff-only",
            )
        )
        return 1, lines
    if state["ahead"]:
        lines.append(
            Line(
                "ok",
                f"{NOTICE_PREFIX} branch {state['branch']} has local commits not on {state['target']}; not updating.",
            )
        )
        lines.append(Line("ok", "  Rebase or merge it yourself when you are ready."))
        return 1, lines
    dirty = output(root, "status", "--porcelain", "--untracked-files=no")
    if dirty is None:
        lines.append(Line("error", f"{NOTICE_PREFIX} could not read the working tree state."))
        return 1, lines
    if dirty:
        lines.append(
            Line(
                "ok",
                f"{NOTICE_PREFIX} the working tree has uncommitted changes; commit or stash them first:",
            )
        )
        lines += [Line("ok", f"  {line}") for line in dirty.splitlines()]
        return 1, lines
    if state["explicit"]:
        done = git(root, "merge", "--quiet", "--ff-only", state["target"], timeout=PULL_TIMEOUT)
    else:
        done = git(root, "pull", "--quiet", "--ff-only", timeout=PULL_TIMEOUT)
    if done is None or done.returncode != 0:
        detail = (done.stderr or done.stdout).strip() if done else "git did not run"
        lines.append(Line("error", f"{NOTICE_PREFIX} fast-forward failed: {detail}"))
        return 1, lines
    head = output(root, "log", "-1", "--oneline") or ""
    lines.append(Line("ok", f"{NOTICE_PREFIX} updated branch {state['branch']} to {state['target']}: {head}"))
    return 0, lines


def print_lines(lines: list[Line]) -> None:
    """Print lines to the streams the CLI has always used."""
    for line in lines:
        print(line.message, file=sys.stderr if line.level == "error" else sys.stdout)


def describe(root: Path, branch: str | None = None) -> int:
    """Report whether an update is available; change nothing but remote refs."""
    code, lines = check_lines(root, branch)
    print_lines(lines)
    return code


def update(root: Path, branch: str | None = None) -> int:
    """Fast-forward the checkout to its upstream or a named branch when that is safe."""
    code, lines = apply_lines(root, branch)
    print_lines(lines)
    return code


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="stash-skill update",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--check", action="store_true", help="report whether an update is available; change nothing")
    parser.add_argument("--branch", metavar="NAME",
                        help="compare with and fast-forward to origin/NAME instead of the upstream")
    parser.add_argument("--notify", action="store_true", help="print the cached update notice (used by the launcher)")
    args = parser.parse_args()
    root = checkout_root()
    try:
        if args.notify:
            notify()
            return 0
        if args.check:
            return describe(root, args.branch)
        return update(root, args.branch)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
