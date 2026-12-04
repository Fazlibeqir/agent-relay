# Project X custom runner

Project X uses a separate, Notion-backed runner on its `agent-run` branch. Updating Agent Relay's standard template does not update that runner. This patch was prepared against its local `6d78328` baseline; it does not contain gameplay or asset edits.

`continuation-and-clips.patch` changes its serial/parallel selection to prefer eligible started work, keeps automatic failures out of the human queue, mirrors each reviewed percentage to the local task file, and retains tasks whose review clip is missing. A failed parallel lane or capture goes to serial repair. Existing dependency, evidence, HUMAN, provider and budget rules still apply.

`relay_review_ready.py` belongs in the game's `ops/` directory. It checks the pending review, build equivalence, video attachment identity and checksum. It does not approve a task or invent video evidence. Clips are produced by the game's existing recorder; no footage is generated merely by installing this patch.

With the game worker stopped, check the patch against that checkout using `git apply --check <patch>`, apply it with `git apply <patch>`, and copy the helper to `ops/relay_review_ready.py`. Preserve any existing runner edits. If the patch does not match, reconcile the custom runner rather than replacing its files. An interrupted Notion review still needs board reconciliation before restart.

Validation: shell syntax checks; isolated shell flows for missing/ready clips and serial retries; readiness-helper unit tests. No game acceptance percentage, Notion property or human signoff is changed by installation.
