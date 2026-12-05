# Project X custom runner

Project X uses a separate, Notion-backed runner on its `agent-run` branch. Updating Agent Relay's standard template does not update that runner. This patch was prepared against its local `6d78328` baseline; it does not contain gameplay or asset edits.

`continuation-and-clips.patch` changes its serial/parallel selection to prefer eligible started work, keeps automatic failures out of the human queue, mirrors each reviewed percentage to the local task file, and retains tasks whose review clip is missing. A failed parallel lane or capture goes to serial repair. Existing dependency, evidence, HUMAN, provider and budget rules still apply.

`relay_review_ready.py` and `relay_review_clip.py` belong in the game's `ops/` directory, alongside its existing `record_review_video.py`. Readiness checks use the custom runtime's existing state, paths and fingerprint APIs; they do not require the standard template's newer review methods. They verify task and code identity, build equivalence, attachment checksum and ffprobe video metadata. Missing ffprobe, corrupt footage and changed builds leave capture unfinished.

With the game worker stopped, check the patch against that checkout using `git apply --check <patch>`, apply it with `git apply <patch>`, and copy both helpers to `ops/`. Preserve any existing runner edits. If the patch does not match, reconcile the custom runner rather than replacing its files. An interrupted Notion review still needs board reconciliation before restart.

Capture retries validate existing footage before reusing it. A changed implementation or task creates a new numbered review while preserving earlier feedback. `--retry-pending` includes previous-build reviews rather than silently skipping them. Missing scenarios and recording failures return nonzero and remain capture work. Final video metadata records whether an audio stream exists; optional Piper narration never substitutes for a gameplay outcome. No helper approves a HUMAN gate, and a scripted clip does not establish feel or independent code-review acceptance.

Validation: shell syntax checks; isolated shell flows for missing/ready clips and serial retries; readiness-helper unit tests. No game acceptance percentage, Notion property or human signoff is changed by installation.
