# Access checks: which AI may take which role

Before the relay hands a role (dispatcher, builder, reviewer) to an AI tool, it can know what that tool can actually reach, instead of trusting what the settings
say it can. Open the project's **AIs & settings** page, **AI project access** card.

## What can be checked

| Check | What it proves | Costs |
|---|---|---|
| **Check access** (per tool) | The tool can read a file and write a file in a throw-away git folder under `.relay/` | 1 short AI call |
| **Check `<connector>`** (per tool, read only) | The tool can reach the project's real resource (for Project X, the Notion board) and read text that is on it | 1 short AI call |
| **Check test command** | The project's `testCommand` runs in the project and exits cleanly | runs the command once, no AI call |

The relay must be stopped. Every result is remembered in `.relay/project-access.json` and forgotten when the tool's launcher file changes (an update) or, for the
test command, when `testCommand` changes.

## Connector checks (opt in, in `relay.project.json`)

```json
{
  "testCommand": "python -m unittest",
  "connectorChecks": {
    "notion": {
      "resource": "https://www.notion.so/your-board-address",
      "expect": "text that is on the board",
      "roles": ["dispatcher", "reviewer"],
      "readTools": ["mcp__notion__notion-fetch"]
    }
  }
}
```

* `resource` and `expect` are required. The tool is asked to read only `resource` and write what it finds to a file; the check passes only when `expect` is in that file.
* `roles` (default dispatcher and reviewer) are the roles that need the connector. A tool that failed the check is skipped for those roles only; it can still build.
* `readTools` limits Claude Code to those read-only tool permissions. Without it Claude Code may use any connector tool (`mcp__*`); the other tools rely on the
  instruction to read only.
* A tool that passed the check counts as having the capability even when `capabilities` in `relay.settings.json` does not list it.

## What routing does with the results

* **Failed** check: the tool is skipped for the roles that need it, and the relay log says why (`reviewer skips copilot: cannot reach the notion resource ...`).
* **Unchecked**: still used, unless **Use only AI tools that pass** is on; then it is skipped with that reason.
* When the first AI hits its usage limit, the relay hands the role to the next backup that is allowed to take it. If none is, it says why for each backup and waits for
  the limit to reset (the same as before).

The card's **Which AI can take which role** list shows passed / failed / unchecked for every role and tool, and the reason a tool is skipped.

## What has been run

Everything above is covered by tests with a stand-in AI (`tests/test_project_access.py`, `tests/test_role_fallbacks.py`). The command-line flags used to let each real
tool reach a connector (`_run_connector_check` in `dashboard/appapi.py`) have **not** been run against a real Notion board. If a tool does not accept them, the check
reports "failed" and never "passed", because a pass needs the board's text in the result file.
