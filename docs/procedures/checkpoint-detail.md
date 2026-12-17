# Checkpoint detail
> Read by /checkpoint, step 7: closing a PBI's flow, the quarantine items, the archive and evidence in worktrees.

## Closing the PBI's checkpoint
- `pbi_state.py close` closes an open item, with who decided for an approval or a question.
- `pbi_state.py mark` refuses the checkpoint (exit 4) while work is open. Closing with work open is the QA's explicit
  decision only: add `--close-with-open --decided-by "<the QA>"` (what stayed open is kept).
- The dry run and its token, and the write guard's approved content, are asked and checked as in step 5.

## Quarantine
A quarantine waiting on the QA (proposed, a retest that passed, a proposed end; `python <qa>/scripts/quarantine.py <workspace> report`)
is an open item of approval for the QA, closed only after `quarantine.py decide` with the QA's confirmation
(procedures/quarantine.md).

## Evidence in worktrees
When the session ran in a git worktree, or the audit of step 2 says a missing file is in another checkout, run
`python <qa>/scripts/worktree_evidence.py <workspace>` (read only). Captures are git-ignored: no commit or merge carries
them, and removing the worktree deletes them. Copying them with `--yes` is part of saving the session: it only adds files
to the main checkout, never overwrites and checks each copy. Show a conflict or a file git does not ignore; the user
decides those. No worktree is removed here.

## Archive
In a project folder layout (the workspace is `<project>/repo`), close the checkpoint with
`python <qa>/scripts/archive_check.py <workspace>`: it only lists what `_arquivo/` holds with no reason (no row in
`INDICE.md`, older than 30 days) or past its `Delete after` date. Show the list in the summary; deleting anything is
the user's decision, never part of the checkpoint. Exit 2 (not a project folder layout) is not a problem: say nothing.
