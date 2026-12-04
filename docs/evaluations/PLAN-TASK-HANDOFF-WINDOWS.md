# Planning task handoff verification

4 December 2026. Source base: `953f55f`. This change preserves the destination folder and task IDs after Add to Tasks and links back to that task board. Saving a plan remains separate from queuing tasks or starting an AI build.

## QA summary

- **Happy path: passed.** Opened a finished plan, added two tasks to a different project through a confirmation dialog, reloaded the page, reopened the plan, and followed Open task board into the correct Tasks tab. Both tasks remained not started, with their human checks open.
- **Visual: passed.** Inspected the destination, task IDs, action and document in the existing desktop layout. Long destination paths wrap. This was a browser fixture, not a new packaged release or a Fedora test.
- **Console: clean.** No related errors or uncaught exceptions appeared during the successful flow.
- **Network:** the tested plan preview, folder selection, import, reload and project switch succeeded. The browser tool's request-history commands returned no captured requests, so they are not independent evidence of a complete network trace.
- **Edge cases:** automated checks cover preview without mutation, persistence across reload, repeated imports without duplicate tasks, revised drafts retaining the original task provenance, partial imports, corrupt destination data, destination-record write failures, and unknown legacy draft versions.
- **Automated checks: passed.** Eight handoff tests, 22 council tests and three history tests (33 total), JavaScript syntax and diff whitespace checks. The complete Relay suite was not run for this focused change.
- **Cycles:** one implementation cycle; the browser fixture needed an off-screen button scrolled into view and a server-start retry before the successful flow.
- **Status:** complete for the source change. Native packaged installation and Fedora verification remain separate.

The tests used synthetic plans, mocked folder selection and temporary projects, with no provider calls. Initial sandbox runs could not atomically rename temporary files; the final Windows tests ran outside that sandbox with workspace-local temporary storage.

Existing plans without saved destination records say **No task link saved**, because absence of that record does not prove that tasks were never imported. Re-adding a revised plan does not overwrite existing task descriptions or label their original contents as the new draft.
