# Recovering interrupted parallel lanes

Each parallel lane (a task built by one AI in its own work folder) is recorded in `.relay/lanes/<task>.json`: the task, the AI, the lane's branch and folder,
the project commit it started from, and its last verified stage (`building`, `built`, `integrating`). When the build finishes the record also keeps a snapshot of
exactly what the builder left (the lane's commit and a hash of every uncommitted or new file).

At the start of the next parallel round (`par_recover` in `relay-parallel.sh`) every recorded lane is judged:

| Verdict | Meaning | What the relay does |
|---|---|---|
| reuse | The build had finished and nothing in the lane changed | Merges it, runs the full test suite and the review. **No builder is called again.** |
| continue | The builder was interrupted | Keeps the unfinished edits as a hand-over patch; the next builder of the task starts from them |
| decide | Files changed after the build was recorded | Nothing runs on the lane. A "Needs your decision" card lists the changed files: **Accept** keeps them and merges the lane (still tested and reviewed), **Deny** discards the lane and the task is built again |
| merged / gone / discard | Already in the project, folder or branch missing, or you discarded it | The lane is removed |

A task with a finished or waiting lane is never picked by the serial runner or the dispatcher, so it is not built twice.
Usage-limit stops keep working as before (the edits and session are handed to the next builder).

## The Project X board (custom runner)

When a run is cut off during the Notion review, `board_resume` looks at the local review queue. If the reviewer's note for the task is already there, the review
reached the board: the relay records it, marks the cut-off call interrupted and does **not** repeat the write. If nothing local shows it either way, the relay still
blocks and asks you to reconcile, because it cannot read the Notion board itself and a review that ended in an error may still have written there.

## Not done

* The custom Project X runner script (`relay.sh`) is not in this repository, so the lane ledger is wired into the generated parallel runner only; the board probe
  is in the shared runtime that the custom runner calls (`board-resume`).
* Nothing here was run against a real Notion board or real AI tools; the tests use stand-in tools in a real git repository.
