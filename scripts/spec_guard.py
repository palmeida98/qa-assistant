"""
What a change to the automated cases of a workspace can hide (procedures/rules.md §19). Read only.

    python scripts/spec_guard.py <workspace> check [--base REF] [--json] [FILE ...]
    python scripts/spec_guard.py <workspace> changed [--base REF]

The files are the Playwright specs of `<workspace>/e2e/` (`*.spec.ts`, `*.spec.js`, `node_modules/` left out) and
`playwright.config.*`, and the Maestro flows of `mobile.flows` in project.yaml (`*.yaml`; helpers `_*.yaml` are read
for weakening but not for a missing assertion). Each is compared with its version at the workspace's git base
(`--base`, default `HEAD`); a file that is new, or a workspace that is not a git repository, is compared with nothing.

`check` lists, per file, the findings a fresh-context review must justify:

- `assertion-removed`: an assertion line of the base is no longer there (removed or changed);
- `no-assertion`: a Playwright test with no `expect`, or a flow whose last step is not an assertion;
- `skip-added`: `test.skip`, `.fixme`, `.only`, `test.fail` or `optional: true` added;
- `timeout-raised`: a timeout value added or raised (`timeout:`, `setTimeout(`);
- `retries-raised`: a `retries:` value added or raised;
- `fixed-wait`: `waitForTimeout(` added;
- `soft-assertion`: `expect.soft(` added.

`changed` prints the new and changed files, one per line, relative to the workspace: the ones that run three times
before their first result is recorded.

Exit codes: 0 nothing found (check) or listed (changed); 1 findings to review; 2 wrong usage.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PW_ASSERT = re.compile(r"\bexpect(?:\.soft)?\s*\(")
FLOW_ASSERT = re.compile(r"^\s*-\s*(assert\w*|extendedWaitUntil)\b")
PW_SKIP = re.compile(r"\btest(?:\.describe)?\.(?:skip|fixme|only|fail)\s*\(|\.only\s*\(")
FLOW_SKIP = re.compile(r"\boptional\s*:\s*true\b")
TIMEOUT = re.compile(r"(?:\btimeout\s*:\s*|setTimeout\s*\(\s*)([\d_]+)")
RETRIES = re.compile(r"\bretries\s*:\s*[^,\n]*?(\d+)")
FIXED_WAIT = re.compile(r"\bwaitForTimeout\s*\(")
SOFT = re.compile(r"\bexpect\.soft\s*\(")
PW_TEST = re.compile(r"(?<![\w.])test\s*\(\s*([\"'`])(.*?)\1")


class UsageError(Exception):
    pass


def _numbers(pattern: re.Pattern, text: str) -> list[int]:
    return [int(m.group(1).replace("_", "")) for m in pattern.finditer(text)]


def _lines(pattern: re.Pattern, text: str) -> list[str]:
    return [" ".join(line.split()) for line in text.splitlines() if pattern.search(line)]


def _raised(before: list[int], after: list[int]) -> list[int]:
    """The values of `after` above every value of `before`; all of them when `before` has none (added)."""
    top = max(before, default=None)
    return [v for v in after if top is None or v > top]


def _added_lines(pattern: re.Pattern, before: str, after: str) -> list[str]:
    old = _lines(pattern, before)
    out = []
    for line in _lines(pattern, after):
        if line in old:
            old.remove(line)
        else:
            out.append(line)
    return out


def playwright_tests_without_assertion(text: str) -> list[str]:
    """The titles of the tests whose body (up to the next test) has no `expect(`."""
    found = list(PW_TEST.finditer(text))
    out = []
    for i, m in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        if not PW_ASSERT.search(text[m.end():end]):
            out.append(m.group(2))
    return out


def flow_ends_without_assertion(text: str) -> bool:
    """Whether the last command of a flow (after its `---` header) is not an assertion."""
    body = text.split("\n---", 1)[1] if "\n---" in text or text.startswith("---") else text
    commands = [line for line in body.splitlines() if re.match(r"^-\s*\S", line)]
    return bool(commands) and not FLOW_ASSERT.match(commands[-1])


def findings(before: str, after: str, kind: str, helper: bool = False) -> list[dict]:
    """What the change from `before` to `after` can hide. `kind` is "playwright", "config" or "flow"."""
    out: list[dict] = []

    def add(rule: str, detail: str) -> None:
        out.append({"rule": rule, "detail": detail})

    assert_re = FLOW_ASSERT if kind == "flow" else PW_ASSERT
    if kind != "config":
        kept = _lines(assert_re, after)
        for line in _lines(assert_re, before):
            if line in kept:
                kept.remove(line)
            else:
                add("assertion-removed", line)
    if kind == "playwright":
        for title in playwright_tests_without_assertion(after):
            add("no-assertion", title)
    elif kind == "flow" and not helper and flow_ends_without_assertion(after):
        add("no-assertion", "the last step is not an assertion")
    skip = FLOW_SKIP if kind == "flow" else PW_SKIP
    for line in _added_lines(skip, before, after):
        add("skip-added", line)
    for value in _raised(_numbers(TIMEOUT, before), _numbers(TIMEOUT, after)):
        add("timeout-raised", str(value))
    for value in _raised(_numbers(RETRIES, before), _numbers(RETRIES, after)):
        add("retries-raised", str(value))
    if kind != "flow":
        for line in _added_lines(FIXED_WAIT, before, after):
            add("fixed-wait", line)
        for line in _added_lines(SOFT, before, after):
            add("soft-assertion", line)
    return out


def kind_of(rel: str) -> str:
    name = os.path.basename(rel)
    if name.startswith("playwright.config."):
        return "config"
    return "flow" if name.endswith((".yaml", ".yml")) else "playwright"


def files(workspace: str) -> list[str]:
    """The specs, the Playwright config and the flows of the workspace, relative to it."""
    out = []
    e2e = os.path.join(workspace, "e2e")
    if os.path.isdir(e2e):
        for root, dirs, names in os.walk(e2e):
            dirs[:] = [d for d in dirs if d not in ("node_modules", "test-results", "playwright-report")]
            for n in names:
                if re.search(r"\.spec\.[jt]s$", n) or (root == e2e and n.startswith("playwright.config.")):
                    out.append(os.path.relpath(os.path.join(root, n), workspace))
    flows = flows_folder(workspace)
    if flows and os.path.isdir(os.path.join(workspace, flows)):
        for root, _, names in os.walk(os.path.join(workspace, flows)):
            out += [os.path.relpath(os.path.join(root, n), workspace) for n in names if n.endswith((".yaml", ".yml"))]
    return sorted(out)


def flows_folder(workspace: str) -> str | None:
    try:
        import yaml
        from common import read_project
    except ImportError:         # no PyYAML: only e2e/ is read
        return None
    try:
        proj = read_project(workspace)
    except (OSError, yaml.YAMLError):       # no project.yaml or unreadable: only e2e/ is read
        return None
    if not isinstance(proj, dict):
        return None
    mobile = proj.get("mobile") if isinstance(proj.get("mobile"), dict) else {}
    return str(mobile.get("flows") or "") or None


def base_text(workspace: str, rel: str, base: str) -> str | None:
    """The file at the git base, or None when it is not there (a new file, or no git repository)."""
    r = subprocess.run(["git", "-C", workspace, "show", f"{base}:./{rel.replace(os.sep, '/')}"],
                       capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else None


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def changed(workspace: str, base: str) -> list[str]:
    return [rel for rel in files(workspace) if base_text(workspace, rel, base) != _read(os.path.join(workspace, rel))]


def check(workspace: str, base: str, only: list[str] | None = None) -> dict[str, list[dict]]:
    report = {}
    for rel in only or files(workspace):
        path = os.path.join(workspace, rel)
        if not os.path.isfile(path):
            raise UsageError(f"{rel}: not a file of the workspace")
        before = base_text(workspace, rel, base) or ""
        found = findings(before, _read(path), kind_of(rel), helper=os.path.basename(rel).startswith("_"))
        if found:
            report[rel] = found
    return report


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip(),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workspace")
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="list what a change can hide")
    c.add_argument("files", nargs="*", help="files relative to the workspace (default: every spec and flow)")
    c.add_argument("--base", default="HEAD", help="git base of the comparison (default HEAD)")
    c.add_argument("--json", action="store_true")
    g = sub.add_parser("changed", help="list the new and changed specs and flows")
    g.add_argument("--base", default="HEAD")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    workspace = os.path.abspath(args.workspace)
    if not os.path.isdir(workspace):
        print(f"{args.workspace}: not a folder", file=sys.stderr)
        return 2
    try:
        if args.command == "changed":
            for rel in changed(workspace, args.base):
                print(rel)
            return 0
        only = [os.path.relpath(os.path.abspath(f), workspace) if os.path.isabs(f) else f for f in args.files]
        report = check(workspace, args.base, only or None)
    except UsageError as e:
        print(str(e), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif not report:
        print("nothing found: no assertion removed, no test without one, no skip, timeout, retry or wait added")
    else:
        for rel, found in report.items():
            for f in found:
                print(f"{rel}: {f['rule']}: {f['detail']}")
        print("review: procedures/rules.md section 19 (each finding justified by the case, or the case is a Question)")
    return 1 if report else 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
