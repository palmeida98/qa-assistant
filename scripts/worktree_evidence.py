"""
Evidence that exists only in another git worktree of the workspace (technique-workspaces.md section 7.1).

    python scripts/worktree_evidence.py <workspace> [--yes] [--json]

Captures and videos are usually git-ignored (they stay on the QA's computer). When a session runs in a git worktree they
are written there, the commit and the merge do not carry them, and removing the worktree deletes them without a word:
the run log then names proof that no longer exists. This lists them and, with --yes, copies them to the same path of the
main checkout.

- Only `evidence/`, and only files git ignores: a file git does not ignore is listed apart, to be committed or ignored
  by the user (git itself refuses to remove a worktree that has one).
- Never overwrites, moves or deletes: a file that exists in the main checkout with other content is a conflict, shown
  and left alone. Each copy is checked by its SHA-256. Links are not followed.

Exit codes: 0 nothing left only in a worktree (or all copied) · 1 files still only in a worktree, or a conflict ·
2 usage, or the workspace is not the top of a git repository
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import workspace_git as wg
from common import OutsideWorkspace, evidence_local, workspace_path

FOLDER = "evidence"


def checkouts(workspace: str) -> list[str]:
    """Every checkout of the workspace's repository that exists on disk, the main one first ([] without git, or when
    the workspace is not the top of its repository)."""
    if not wg.own_repository(workspace):
        return []
    r = wg.git(workspace, "worktree", "list", "--porcelain")
    if r.returncode != 0:
        return []
    paths = [x[len("worktree "):] for x in r.stdout.splitlines() if x.startswith("worktree ")]
    return [p for p in paths if os.path.isdir(p)]


def _others(checkout: str, *flags: str) -> list[str]:
    out = wg.git_ok(checkout, "ls-files", "--others", *flags, "--exclude-standard", "-z", "--", FOLDER)
    return [p for p in out.split("\0") if p and os.path.isfile(os.path.join(checkout, p))
            and not os.path.islink(os.path.join(checkout, p))]


def digest(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scan(workspace: str) -> dict:
    """{"main", "only": [(worktree, path)], "conflicts": [...], "not_ignored": [...]}. Read only."""
    every = checkouts(workspace)
    out = {"main": every[0] if every else "", "only": [], "conflicts": [], "not_ignored": []}
    for tree in every[1:]:
        for rel in _others(tree, "--ignored"):
            target = os.path.join(every[0], rel)
            if not os.path.lexists(target):
                out["only"].append((tree, rel))
            elif not os.path.isfile(target) or digest(target) != digest(os.path.join(tree, rel)):
                out["conflicts"].append((tree, rel))
        out["not_ignored"] += [(tree, rel) for rel in _others(tree)
                               if not os.path.lexists(os.path.join(every[0], rel))]
    return out


def elsewhere(workspace: str, paths: list[str], every: list[str]) -> dict[str, str]:
    """{path: checkout} of the files missing in `workspace` that another checkout (`every`, from checkouts()) has; the
    main one wins."""
    here = os.path.realpath(workspace)
    others = [c for c in every if os.path.realpath(c) != here]
    found = {}
    for p in paths:
        rel = evidence_local(workspace, p)
        where = next((c for c in others if glob.glob(os.path.join(glob.escape(c), rel)) or os.path.exists(os.path.join(c, rel))),
                     None)      # the run log may name a pattern
        if where:
            found[p] = where
    return found


def copy(main_root: str, tree: str, rel: str) -> None:
    """Copies one file to the main checkout, checked by its SHA-256; never replaces an existing one (FileExistsError)."""
    source, target = os.path.join(tree, rel), workspace_path(main_root, rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".~qa-", dir=os.path.dirname(target))
    os.close(fd)
    try:
        shutil.copy2(source, tmp)
        if digest(tmp) != digest(source):
            raise OSError(f"{rel}: the copy differs from the original")
        os.link(tmp, target)        # fails when the target exists: nothing is ever overwritten
    finally:
        os.remove(tmp)


def _show(title: str, items: list[tuple[str, str]]) -> None:
    trees: dict[str, dict[str, int]] = {}
    for tree, rel in items:
        folders = trees.setdefault(tree, {})
        batch = "/".join(os.path.dirname(rel).split("/")[:2])      # evidence/<batch>: one line each, --json has the files
        folders[batch] = folders.get(batch, 0) + 1
    for tree, folders in trees.items():
        print(f"{title} {tree}: {sum(folders.values())} file(s)")
        for folder, n in sorted(folders.items()):
            print(f"  {folder}/ ({n})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Evidence that exists only in another git worktree of the workspace.")
    ap.add_argument("workspace")
    ap.add_argument("--yes", action="store_true", help="copy the files to the main checkout (never overwrites)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    workspace = os.path.abspath(a.workspace)
    try:
        if not os.path.isdir(workspace) or not wg.own_repository(workspace):
            print(f"ERROR: {workspace} is not the top of a git repository", file=sys.stderr)
            return 2
        found = scan(workspace)
    except (wg.UsageError, wg.Failed) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    copied, failed = [], []
    for tree, rel in found["only"] if a.yes else []:
        try:
            copy(found["main"], tree, rel)
            copied.append(rel)
        except FileExistsError:     # two worktrees with the same path: the same content is fine, another is not
            if digest(os.path.join(found["main"], rel)) != digest(os.path.join(tree, rel)):
                found["conflicts"].append((tree, rel))
        except (OSError, OutsideWorkspace) as e:
            failed.append(f"{rel}: {e}")
    left = bool(found["conflicts"] or failed or (found["only"] and not a.yes))
    if a.json:
        print(json.dumps({**found, "copied": copied, "failed": failed}, ensure_ascii=False, indent=1))
        return 1 if left else 0
    if a.yes:
        print(f"copied to {found['main']}: {len(copied)} file(s), each checked by SHA-256")
    elif found["only"]:
        _show("only in", found["only"])
        print("Removing a worktree deletes them. To copy them to the main checkout add --yes (never overwrites).")
    _show("CONFLICT (another content in the main checkout, left alone) in", found["conflicts"])
    _show("not ignored by git (commit or ignore them; not copied) in", found["not_ignored"])
    for line in failed:
        print(f"FAILED: {line}", file=sys.stderr)
    if not (found["only"] or found["conflicts"] or found["not_ignored"]):
        print("no evidence is only in a worktree")
    return 1 if left else 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
