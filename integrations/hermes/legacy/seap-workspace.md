---
name: seap-workspace
description: "Choose a workspace and reserve change surfaces; Worktree preservation -> `references/preservation.md`"
---

# Choose a workspace and reserve change surfaces

Inspect registered worktrees, actual root, branch, live owners and the latest candidate first. Give each independent board writer its own worktree; read-only work needs no new tree. Reuse the same chain's assigned tree on correction only when the writer is inactive and the revision matches. Scratch is for probes, never durable edits. Do not touch unrelated changes in the primary checkout. It is not a writing workspace.

Check destination space including LFS, intermediates, binaries, concurrent reservations and the free-space floor. Unknown cost means wait before allocation. In LFS projects provision the assigned tree and verify real asset bytes before testing. Name one landing and cleanup owner. Separate actual prerequisites from write overlap: on isolated branches, resolve file conflicts at landing, not with writer-confirmation cards. Keep scope explicit; never share a writable checkout. Honor mandatory reservations and serialize shared build, editor and runtime use across trees.

Before handing off, compare intended paths and the actual post-hook commit/tree. At authorized landing recheck the user's current target branch and tip, preflight the exact verified commit and stop for conflicting work, active operations or changed target. Never reset, switch, auto-stash or push. Verify target ancestry, expected tree and post-merge checks before cleanup. Report candidate, integration and cleanup separately.

For board writers using SEAP claims, select `claim --isolated` only in the assigned named linked tree. Require independent verification of the chain, branch, candidate and live ownership; a disk estimate cannot authorize reuse. Reserve shared resources by their canonical project names across branches.

Before authorized cleanup, follow [worktree preservation](references/preservation.md). If the procedure is unavailable, leave uncertain worktrees and evidence intact and refer cleanup to the owner.
