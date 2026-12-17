"""Audit of 17.12.2026: evidence only in a worktree, keys written twice in project.yaml, a workbook without one of the
sheets, raw Maestro reports among the batches, and a checkout behind its upstream.

python -m unittest discover -s tests   (from the root of qa-assistant)

Fictional workspaces in temporary folders, with git's hook variables dropped and a temporary global configuration.
"""

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tests", "golden")]

import common
import openpyxl
import qa_report as qr
import run_log
import validate_project
import workspace_git as wg
import workspace_select
import worktree_evidence as we
from build_fixture import build

from adapters.excel import ConfigError, ExcelAdapter
from adapters.excel.base import workbook_config
from adapters.tracker.base import evidence_path

with open(os.path.join(ROOT, "adapters", "excel", "example.yaml"), encoding="utf-8") as _f:
    CFG = yaml.safe_load(_f)

HOOKS = ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_PREFIX", "GIT_COMMON_DIR")


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data.encode("utf-8") if isinstance(data, str) else data)


def run(function, *args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = function(*args)
    return code, out.getvalue(), err.getvalue()


class Git(unittest.TestCase):
    """A workspace that is a repository, with one worktree."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = os.path.realpath(tmp.name)
        config = os.path.join(self.base, "gitconfig")
        write(config, "[user]\n\tname = QA\n\temail = qa@example.com\n[commit]\n\tgpgsign = false\n")
        env = {k: v for k, v in os.environ.items() if k not in HOOKS}
        env.update(GIT_CONFIG_GLOBAL=config, GIT_CONFIG_NOSYSTEM="1", HOME=self.base)
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.ws, self.tree = os.path.join(self.base, "repo"), os.path.join(self.base, "tree")
        os.makedirs(self.ws)
        self.git("init", "-q", "--initial-branch=main")
        write(os.path.join(self.ws, ".gitignore"), "evidence/**/*.png\n")
        write(os.path.join(self.ws, "project.yaml"), "project: Demo Shop\ntracker: linear\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.git("worktree", "add", "-q", "-b", "work", self.tree)

    def git(self, *args, cwd=None):
        subprocess.run(["git", "-C", cwd or self.ws, *args], check=True, capture_output=True)


class WorktreeEvidence(Git):
    PNG = "evidence/b1/TC-CHK-001.png"

    def test_lists_then_copies_and_never_touches_the_worktree(self):
        write(os.path.join(self.tree, self.PNG), b"capture")
        code, out, _ = run(we.main, [self.ws])
        self.assertEqual(code, 1)
        self.assertIn("evidence/b1/ (1)", out)
        self.assertFalse(os.path.exists(os.path.join(self.ws, "evidence")), "the list writes nothing")
        code, out, _ = run(we.main, [self.ws, "--yes"])
        self.assertEqual(code, 0, out)
        with open(os.path.join(self.ws, self.PNG), "rb") as f:
            self.assertEqual(f.read(), b"capture")
        self.assertTrue(os.path.exists(os.path.join(self.tree, self.PNG)))
        self.assertEqual(os.listdir(os.path.join(self.ws, "evidence", "b1")), ["TC-CHK-001.png"], "no temporary file left")
        self.assertEqual(run(we.main, [self.ws])[0], 0)

    def test_the_copy_goes_to_the_main_checkout_also_when_run_from_the_worktree(self):
        write(os.path.join(self.tree, self.PNG), b"capture")
        self.assertEqual(run(we.main, [self.tree, "--yes"])[0], 0)
        self.assertTrue(os.path.isfile(os.path.join(self.ws, self.PNG)))

    def test_a_conflict_is_shown_and_left_alone(self):
        write(os.path.join(self.tree, self.PNG), b"new")
        write(os.path.join(self.ws, self.PNG), b"old")
        code, out, _ = run(we.main, [self.ws, "--yes"])
        self.assertEqual(code, 1)
        self.assertIn("CONFLICT", out)
        with open(os.path.join(self.ws, self.PNG), "rb") as f:
            self.assertEqual(f.read(), b"old")

    def test_two_worktrees_with_the_same_path_and_other_content_conflict(self):
        second = os.path.join(self.base, "second")
        self.git("worktree", "add", "-q", "-b", "other", second)
        write(os.path.join(self.tree, self.PNG), b"one")
        write(os.path.join(second, self.PNG), b"two")
        code, out, _ = run(we.main, [self.ws, "--yes"])
        self.assertEqual(code, 1)
        self.assertIn("CONFLICT", out)

    def test_a_file_git_does_not_ignore_and_a_link_are_not_copied(self):
        write(os.path.join(self.tree, "evidence/b1/export.csv"), "a;b")
        os.symlink(os.path.join(self.base, "gitconfig"), os.path.join(self.tree, self.PNG))
        code, out, _ = run(we.main, [self.ws, "--yes"])
        self.assertEqual(code, 0)
        self.assertIn("not ignored by git", out)
        self.assertFalse(os.path.exists(os.path.join(self.ws, "evidence")))

    def test_a_folder_without_git_is_a_usage_error(self):
        plain = os.path.join(self.base, "plain")
        os.makedirs(plain)
        self.assertEqual(run(we.main, [plain])[0], 2)

    def test_the_audit_says_where_the_missing_file_is(self):
        write(os.path.join(self.tree, self.PNG), b"capture")
        doc = {"run": {"platform": "web", "build": "1.0.0"}, "results": [
            {"tc": "TC-CHK-001", "status": "Pass", "actual_result": "ok", "ts": "2026-12-17T10:00:00", "evidence": [self.PNG]}]}
        write(os.path.join(self.ws, "runs", "batch_web_01.json"), json.dumps(doc))
        proj = common.read_project(self.ws)
        entry = qr.audit(self.ws, proj, qr.load_batches(self.ws, proj))["batches"][0]
        self.assertEqual(list(entry["missing_in_worktrees"]), [self.PNG])
        self.assertTrue(any("worktree_evidence.py" in text for text, _ in qr._audit_flags(entry)))
        run(we.main, [self.ws, "--yes"])
        entry = qr.audit(self.ws, proj, qr.load_batches(self.ws, proj))["batches"][0]
        self.assertEqual((entry["missing_evidence"], entry["missing_in_worktrees"]), ([], {}))

    def test_a_capture_kept_in_the_main_checkout_is_not_missing_for_a_worktree(self):
        write(os.path.join(self.ws, self.PNG), b"capture")
        item = {"tc": "TC-CHK-001", "status": "Pass", "ts": "2026-12-17T10:00:00", "evidence": ["evidence/b1/TC-CHK-001*.png", "evidence/b1/lost.png"]}
        write(os.path.join(self.tree, "runs", "batch_web_01.json"), json.dumps({"run": {"platform": "web"}, "results": [item]}))
        proj = common.read_project(self.tree)
        entry = qr.audit(self.tree, proj, qr.load_batches(self.tree, proj))["batches"][0]
        self.assertEqual(entry["missing_evidence"], ["TC-CHK-001: evidence/b1/lost.png"])
        self.assertEqual((entry["evidence_in_main_checkout"], entry["missing_in_worktrees"]), (["evidence/b1/TC-CHK-001*.png"], {}))
        self.assertEqual(entry["evidence_counts"], {"valid": 1, "invalid": 0, "missing": 1})

    def audit_of(self, workspace, evidence):
        item = {"tc": "TC-CHK-001", "status": "Pass", "actual_result": "ok", "ts": "2026-12-17T10:00:00", "evidence": evidence}
        write(os.path.join(workspace, "runs", "batch_web_01.json"), json.dumps({"run": {"platform": "web"}, "results": [item]}))
        proj = common.read_project(workspace)
        return qr.audit(workspace, proj, qr.load_batches(workspace, proj))["batches"][0]

    def test_an_absolute_path_of_a_removed_worktree_is_found_in_the_main_checkout(self):
        inner = os.path.join(self.ws, ".claude", "worktrees", "old")
        self.git("worktree", "add", "-q", "-b", "old", inner)
        path = os.path.join(inner, self.PNG)
        write(path, b"capture")
        entry = self.audit_of(self.ws, [path])      # alive: the proof is only there, and that is said before it is lost
        self.assertEqual(list(entry["missing_in_worktrees"]), [path])
        write(os.path.join(self.ws, self.PNG), b"capture")
        self.git("worktree", "remove", "--force", inner)
        entry = self.audit_of(self.ws, [path, os.path.join(inner, "evidence/b1/lost.png")])
        self.assertEqual(entry["missing_evidence"], [f"TC-CHK-001: {inner}/evidence/b1/lost.png"])
        self.assertEqual(entry["evidence_counts"], {"valid": 1, "invalid": 0, "missing": 1})
        self.assertEqual(self.audit_of(self.tree, [path])["evidence_in_main_checkout"], [path])
        self.assertEqual(evidence_path(self.ws, path), os.path.join(self.ws, self.PNG))

    def test_only_the_workspaces_own_evidence_is_made_relative(self):
        for path in (self.PNG, os.path.join(self.base, "other", self.PNG), os.path.join(self.ws, "notes.png")):
            self.assertEqual(common.evidence_local(self.ws, path), path)
        os.makedirs(os.path.join(self.ws, "docs"))
        inside = os.path.join(self.ws, "docs", "evidence", "a.png")
        self.assertEqual(common.evidence_local(self.ws, inside), inside)
        self.assertEqual(common.evidence_local(self.ws, os.path.join(self.ws, self.PNG)), self.PNG)
        self.assertEqual(common.evidence_local(self.tree, os.path.join(self.tree, self.PNG)), self.PNG)
        self.assertEqual(common.evidence_local(self.tree, os.path.join(self.ws, self.PNG)), self.PNG)

    def test_the_run_log_writes_relative_paths_and_marks_an_old_absolute_one(self):
        write(os.path.join(self.ws, "project.yaml"), yaml.safe_dump(
            {"project": "Demo Shop", "tracker": "jira", "jira": {"results": {"statuses": {"Pass": "PASSED", "Fail": "FAILED"}}}}))
        write(os.path.join(self.ws, "tracker", "cases.json"), json.dumps({"cases": [{"id": "TC-CHK-001", "title": "x"}]}))
        path = os.path.join(self.ws, self.PNG)
        log, _ = run_log.add(self.ws, "batch_web_02", "TC-CHK-001", "Fail", "seen", evidence=[path, self.PNG])
        def item():
            with open(log, encoding="utf-8") as f:
                return json.load(f)["results"][0]
        self.assertEqual(item()["evidence"], self.PNG)
        run_log.attach(self.ws, "batch_web_02", "TC-CHK-001", evidence=[path, path.replace(".png", "_2.png")])
        self.assertEqual(item()["evidence"], [self.PNG, self.PNG.replace(".png", "_2.png")])
        with open(log, encoding="utf-8") as f:
            doc = json.load(f)
        doc["results"][0]["evidence"] = path
        write(log, json.dumps(doc))
        run_log.attach(self.ws, "batch_web_02", "TC-CHK-001", evidence=[self.PNG])
        self.assertEqual(item()["evidence"], path)
        run_log.attach(self.ws, "batch_web_02", "TC-CHK-001", invalid=[self.PNG], reason="blank")
        self.assertEqual([m["path"] for m in item()["evidence_invalid"]], [path])


class Behind(Git):
    def test_status_and_preflight_say_how_far_behind(self):
        remote = os.path.join(self.base, "remote.git")
        subprocess.run(["git", "init", "-q", "--bare", remote], check=True, capture_output=True)
        self.git("remote", "add", "origin", remote)
        self.git("push", "-q", "-u", "origin", "main")
        self.assertEqual(wg.behind(self.ws), 0)
        self.assertEqual(workspace_select._workspace_warnings(self.ws), [])
        write(os.path.join(self.tree, "context.md"), "newer")
        self.git("add", "-A", cwd=self.tree)
        self.git("commit", "-q", "-m", "newer", cwd=self.tree)
        self.git("push", "-q", "origin", "work:main", cwd=self.tree)
        self.git("fetch", "-q")
        self.assertEqual(wg.behind(self.ws), 1)
        self.assertEqual(wg.behind(self.tree), 0, "no upstream: nothing to compare")
        self.assertIn("1 commit(s) behind", workspace_select._workspace_warnings(self.ws)[0])
        with mock.patch.object(wg, "visibility", return_value=("PRIVATE", "")):
            self.assertIn("BEHIND: 1 commit(s) of origin/main", run(wg.main, [self.ws, "status"])[1])


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = tmp.name

    def test_a_key_written_twice_is_a_problem(self):
        write(os.path.join(self.ws, "project.yaml"),
              "project: Demo\nlist:\n  - {a: 1, a: 2}\ntickets: {x: 1}\nother: {x: 1}\ntickets: {y: 1}\n")
        self.assertEqual(common.duplicate_keys(self.ws), ["list[0].a (lines 3 and 3)", "tickets (lines 4 and 6)"])
        problems, _ = validate_project.validate(self.ws)
        self.assertTrue(any("tickets (lines 4 and 6) is written twice" in p for p in problems), problems)
        self.assertEqual(len(workspace_select._workspace_warnings(self.ws)), 2)

    def test_anchors_merges_and_broken_files_are_not_duplicates(self):
        write(os.path.join(self.ws, "project.yaml"), "a: &x {k: 1}\nb: *x\nc: {<<: *x, k: 2}\n")
        self.assertEqual(common.duplicate_keys(self.ws), [])
        write(os.path.join(self.ws, "project.yaml"), "a: [")
        self.assertEqual(common.duplicate_keys(self.ws), [])

    def two_workbooks(self, **ios):
        cfg = copy.deepcopy(CFG)
        build(os.path.join(self.ws, cfg["file"]))
        sheet = list(cfg["cases"]["sheets"].values())[-1]
        book = openpyxl.load_workbook(os.path.join(self.ws, cfg["file"]))
        del book[sheet]
        book.save(os.path.join(self.ws, "ios.xlsx"))
        cfg["workbooks"] = {"ios": {"file": "ios.xlsx", "batches": ["batch_ios*"], **ios}}
        write(os.path.join(self.ws, "project.yaml"), yaml.safe_dump({"project": "Demo", "tracker": "excel", "excel": cfg}))
        return sheet, common.read_project(self.ws)

    def test_a_workbook_without_a_sheet_must_say_so(self):
        sheet, proj = self.two_workbooks()
        self.assertTrue(any("excel.workbooks.ios" in p and sheet in p for p in validate_project.validate(self.ws)[0]))
        self.assertTrue(str(qr._applied_view(self.ws, proj)("batch_ios_01")).startswith("unknown"))
        sheet, proj = self.two_workbooks(without_sheets=[sheet])
        self.assertEqual(validate_project.other_workbooks_problems(self.ws, proj), [])
        self.assertIsNone(qr._applied_view(self.ws, proj)("batch_ios_01"))
        for file in ("ios.xlsx", os.path.join(self.ws, "ios.xlsx")):
            ad = ExcelAdapter.from_project(self.ws, file=file)
            ad.load()
            self.assertNotIn(sheet, ad.cfg["cases"]["sheets"].values())
        self.assertIn(sheet, ExcelAdapter.from_project(self.ws).cfg["cases"]["sheets"].values(), "the default keeps it")

    def test_without_sheets_refuses_a_name_that_is_no_sheet(self):
        _, proj = self.two_workbooks(without_sheets="Typo")
        with self.assertRaises(ConfigError):
            workbook_config(proj["excel"], "ios.xlsx")

    def test_the_audit_and_the_totals_work_with_every_tracker(self):
        doc = {"run": {"platform": "web"}, "results": [{"tc": "TC-CHK-001", "status": "Pass", "ts": "2026-12-17T10:00:00"}]}
        write(os.path.join(self.ws, "runs", "batch_web_01.json"), json.dumps(doc))
        write(os.path.join(self.ws, "tracker", "sent", "batch_web_01.json"), "{}")
        for tracker, applied in (("jira", "sent"), ("azure-devops", "sent"), ("linear", "unknown")):
            proj = {"project": "Demo", "tracker": tracker}
            with self.subTest(tracker=tracker):
                batches = qr.load_batches(self.ws, proj)
                self.assertTrue(qr.audit(self.ws, proj, batches)["batches"][0]["applied"].startswith(applied))

    def test_a_raw_maestro_report_is_not_a_batch(self):
        os.makedirs(os.path.join(self.ws, "runs"))
        raw = {"platform": "android", "target": "emulator-5554", "ts": "2026-12-17T10:00:00",
               "results": [{"case": "TC-MOB-001", "suggested_status": "Pass"}]}
        log = {"run": {"platform": "android"}, "results": []}
        for name, doc in (("mobile_01", raw), ("batch_android_01", log)):
            write(os.path.join(self.ws, "runs", f"{name}.json"), json.dumps(doc))
        self.assertEqual([b["name"] for b in qr.load_batches(self.ws, {})], ["batch_android_01"])


if __name__ == "__main__":
    unittest.main()
