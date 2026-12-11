"""spec_guard.py (procedures/rules.md §19): what a change to a spec or a flow can hide, compared with the workspace's
git base. Fictional workspaces in a temporary folder; nothing of a real workspace is read.

python -m unittest discover -s tests   (from the root of qa-assistant)
"""

import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts")]

import spec_guard as sg

SPEC = """import { expect, test } from "@playwright/test";

test("TC-SHOP-001 · Add to cart", async ({ page }) => {
  await page.getByRole("button", { name: "Add" }).click();
  await expect(page.getByText("1 item")).toBeVisible();
});

test("TC-SHOP-002 · Remove from cart", async ({ page }) => {
  await page.getByRole("button", { name: "Remove" }).click();
  await expect(page.getByText("Your cart is empty")).toBeVisible();
});
"""

FLOW = """appId: com.example.demoshop
tags: [smoke, android]
---
- launchApp
- tapOn:
    id: "login-button"
- assertVisible: "Products"
"""


def rules(found):
    return sorted(f["rule"] for f in found)


class Findings(unittest.TestCase):
    def test_an_unchanged_spec_has_nothing_to_review(self):
        self.assertEqual(sg.findings(SPEC, SPEC, "playwright"), [])

    def test_a_removed_or_changed_assertion_is_listed_with_its_line(self):
        after = SPEC.replace('await expect(page.getByText("Your cart is empty")).toBeVisible();',
                             'await expect(page.getByText("cart")).toBeVisible();')
        found = sg.findings(SPEC, after, "playwright")
        self.assertEqual(rules(found), ["assertion-removed"])
        self.assertIn("Your cart is empty", found[0]["detail"])

    def test_a_test_without_assertion_is_named(self):
        after = SPEC.replace('  await expect(page.getByText("1 item")).toBeVisible();\n', "")
        found = sg.findings(SPEC, after, "playwright")
        self.assertIn({"rule": "no-assertion", "detail": "TC-SHOP-001 · Add to cart"}, found)

    def test_skip_wait_soft_and_a_longer_timeout_are_listed(self):
        after = (SPEC.replace('test("TC-SHOP-002', 'test.skip("TC-SHOP-002')
                 .replace("  await page.getByRole(\"button\", { name: \"Add\" }).click();",
                          "  await page.waitForTimeout(3000);\n  await page.getByRole(\"button\", { name: \"Add\" })"
                          ".click({ timeout: 60_000 });")
                 .replace('await expect(page.getByText("1 item"))', 'await expect.soft(page.getByText("1 item"))'))
        got = rules(sg.findings(SPEC, after, "playwright"))
        for rule in ("skip-added", "fixed-wait", "soft-assertion", "timeout-raised", "assertion-removed"):
            self.assertIn(rule, got)

    def test_a_config_with_more_retries_or_a_longer_timeout_is_listed(self):
        before = "export default defineConfig({ timeout: 30_000, retries: process.env.CI ? 1 : 0 });"
        after = "export default defineConfig({ timeout: 90_000, retries: process.env.CI ? 3 : 0 });"
        self.assertEqual(rules(sg.findings(before, after, "config")), ["retries-raised", "timeout-raised"])
        self.assertEqual(sg.findings(before, before, "config"), [])

    def test_a_flow_that_does_not_end_with_its_assertion_is_listed(self):
        after = FLOW.replace('- assertVisible: "Products"\n', '- assertVisible: "Products"\n- tapOn: "Menu"\n')
        self.assertEqual(rules(sg.findings(FLOW, after, "flow")), ["no-assertion"])

    def test_an_optional_step_or_a_removed_flow_assertion_is_listed(self):
        after = FLOW.replace('    id: "login-button"', '    id: "login-button"\n    optional: true').replace(
            '- assertVisible: "Products"', '- assertVisible: "Product"')
        self.assertEqual(rules(sg.findings(FLOW, after, "flow")), ["assertion-removed", "skip-added"])

    def test_a_helper_flow_needs_no_final_assertion(self):
        helper = "appId: com.example.demoshop\n---\n- launchApp\n- tapOn: \"Login\"\n"
        self.assertEqual(sg.findings("", helper, "flow", helper=True), [])
        self.assertEqual(rules(sg.findings("", helper, "flow")), ["no-assertion"])


class Workspace(unittest.TestCase):
    def setUp(self):
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        self.ws = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.ws, "e2e", "specs"))
        os.makedirs(os.path.join(self.ws, "e2e", "node_modules", "pkg"))
        os.makedirs(os.path.join(self.ws, "flows"))
        self.write("project.yaml", "project: demo-shop\nmodules: [functional-web, mobile]\nmobile:\n  flows: flows\n")
        self.write("e2e/specs/cart.spec.ts", SPEC)
        self.write("e2e/node_modules/pkg/x.spec.ts", "test('not ours', () => {});\n")
        self.write("flows/TC-MOB-001_login.yaml", FLOW)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "base")

    def tearDown(self):
        shutil.rmtree(self.ws, ignore_errors=True)

    def write(self, rel, text):
        with open(os.path.join(self.ws, rel), "w", encoding="utf-8") as f:
            f.write(text)

    def git(self, *args):
        subprocess.run(["git", "-C", self.ws, *args], check=True, capture_output=True)

    def run_main(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = sg.main([self.ws, *argv])
        return code, out.getvalue()

    def test_the_committed_state_is_clean_and_node_modules_is_not_read(self):
        self.assertEqual(sg.files(self.ws), ["e2e/specs/cart.spec.ts", "flows/TC-MOB-001_login.yaml"])
        self.assertEqual(self.run_main("check")[0], 0)
        self.assertEqual(self.run_main("changed"), (0, ""))

    def test_a_weakened_spec_exits_1_and_names_the_file(self):
        self.write("e2e/specs/cart.spec.ts", SPEC.replace('test("TC-SHOP-002', 'test.skip("TC-SHOP-002'))
        code, out = self.run_main("check")
        self.assertEqual(code, 1)
        self.assertIn("e2e/specs/cart.spec.ts: skip-added", out)
        self.assertIn("rules.md section 19", out)

    def test_changed_lists_new_and_changed_files_only(self):
        self.write("flows/TC-MOB-002_locked.yaml", FLOW)
        self.write("e2e/specs/cart.spec.ts", SPEC + "\n")
        self.assertEqual(self.run_main("changed")[1].split(),
                         ["e2e/specs/cart.spec.ts", "flows/TC-MOB-002_locked.yaml"])

    def test_a_file_outside_the_workspace_is_wrong_usage(self):
        self.assertEqual(self.run_main("check", "e2e/specs/missing.spec.ts")[0], 2)


if __name__ == "__main__":
    unittest.main()
