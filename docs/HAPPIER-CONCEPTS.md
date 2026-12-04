# Shared agent context

Reference: [Happier](https://github.com/happier-dev/happier), inspected 4 December 2026. Its shared control-room and cross-agent session approach informs this change. Relay uses its own implementation; no Happier package or service is installed.

Each standard dispatch now writes `.relay/handoffs/<task>.json` and embeds the same structured context in the builder's task snapshot. Serial and parallel builders receive the task's recent provider/model attempts, latest review feedback, capture failures and next action. Evidence belongs to the named producing task and build; another task's successful test run is never carried over as acceptance. A builder must still inspect the current checkout and run required checks.

Together with continuation-first scheduling and build-bound review clips, this reduces context loss when providers change. It does not implement cross-machine session transfer, remote agent delegation, end-to-end encryption or Happier's advertised scale. Existing routing, independent review, human approval and usage budgets remain in force.
