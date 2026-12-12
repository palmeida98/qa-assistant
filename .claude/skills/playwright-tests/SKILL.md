---
name: playwright-tests
description: "Writes and runs deterministic Playwright specs (.spec.ts) in the workspace's e2e/ folder for cases of the library, runs them, fixes the specs that are wrong and records one result per case in the run log. Use for 'automate these cases with Playwright', 'write the regression suite', 'run the e2e suite', 'turn the passing cases into specs', 'fix the failing specs', 'make the e2e suite green'. Any spec edit in e2e/ comes here (guard and review). A manual or exploratory browser run is /run-tests; planning cases is /plan-tests."
argument-hint: "<TC-… ids | batch name | feature> [author|run|fix]"
metadata:
  intent: "Turn approved web cases into deterministic specs (level N2), run them and record each result with its evidence."
  inputs: "Cases of the library or a planned batch (their steps and expected result), the test environment and its roles from project.yaml."
  config: "environments and roles (functional-web); the evidence policy."
  requires-config: "functional-web"
  tools: "node, @playwright/test pinned in e2e/; spec_guard.py; run_log.py."
  outputs: "Specs and config in e2e/, one result per case in the run log, traces of failures as evidence, the review file, a summary."
  writes: "e2e/, runs/ and evidence/ of the selected workspace only; never qa-assistant, never the application's code."
  approvals: "A request to automate or run covers authoring and running specs on the environment it names (rules.md section 5). Installing packages or browsers (a download), another environment, a write to a workbook or tracker, a commit or push each ask first. A workspace whose CLAUDE.md asks for more keeps it."
  failures: "No node, package or browser: those cases Blocked (tool), never Pass. A failing spec is classified (test bug, environment, application) before it is touched; three fix rounds at most. A tool failure is never a defect."
  resume: "e2e/ and the run log: a case with a result and an unchanged spec is not run again; a new build is a new batch."
  requires-scripts: "scripts/workspace_select.py, scripts/run_log.py, scripts/pw_cli.py, scripts/spec_guard.py, scripts/qa_python.py"
  requires-tools: "node, playwright-cli, .env"
  requires-docs: "procedures/rules.md, procedures/preflight.md, procedures/playwright-tests-detail.md, technique-browser.md, methodology.md"
---

0. Preflight (read only), once per skill and workspace in a session; under a launcher that already validated the
   workspace its paths are used, and a check that cannot run leaves its cases Blocked, never assumed. Find <qa>:
   $QA_ASSISTANT_ROOT, else "root" in ~/.claude/skills/.qa-assistant-source.json, else ../../../qa-assistant from the
   workspace (other layouts: procedures/preflight.md). `python` is what `python3 <qa>/scripts/qa_python.py` prints:
   python <qa>/scripts/workspace_select.py preflight --skill playwright-tests [<project id or name>] [--workspace <path>]
   Exit 0: go on. Other exits, `Route:`, `Next:`, `Ready:`: <qa>/docs/procedures/preflight.md. <qa> or the script
   missing, or exit 3: stop and show it. Documents are in <qa>/docs/; the rules of
   <qa>/docs/procedures/rules.md apply to every step below.
   Commands: procedures/playwright-tests-detail.md.
1. Scope: the cases (ids, a batch, or a feature's cases) and the test environment. Read each case's steps and expected
   result from the library; the expected result comes from the case, never from what the application does now
   (methodology section 5.3). A case not in the library: /plan-tests first. Candidates: technique-browser.md section 13.
2. Prepare e2e/ in the workspace: config, pinned @playwright/test, credentials from .env variables, the base URL
   from one or project.yaml's test environment; neither written in a spec or the config.
   The URL must be a test environment of project.yaml. Installing is a download: ask first. A workspace with its own e2e/ scripts or conventions, or whose CLAUDE.md says how specs
   run, keeps them: follow those, and stop where they conflict with these steps.
3. Author: one spec file per feature, one test per case, the case id first in the title (`TC-… · title`), locators by
   role, label or text before CSS, independent tests; assert what the case's expected result states, not the
   implementation. Existing specs are read first and extended. Unknown locators: read the page with pw_cli.py. A
   doubt about the expected result is a Question.
4. Run `npx playwright test` from e2e/ (list and JUnit reporters, traces on failure); do not drive the browser by hand.
5. Failures, at most three rounds, each one named before it is touched: test bug (selector, wait, wrong data: fix the
   spec), environment or tool (retry once, then Blocked), application bug (keep spec and evidence, never edit
   the application: /manage-bugs). Never loosen an assertion, add a skip or raise a
   timeout to hide a real difference. A test that passed only on retry is flaky.
   New or changed specs, before any result: spec_guard.py, three runs, the fresh-context review (rules.md section 19).
6. Record: mode `flows`, then one run_log.py add per case from the JUnit result (observed text, trace or capture as
   evidence, the run block with the environment and the build OBSERVED). The title's id must exist in the library.
   A reviewer's disagreement: Question. No bug is created here.
7. End with /checkpoint and a summary: cases per status, flaky, Blocked with the reason, Questions, specs changed, the run log path.
