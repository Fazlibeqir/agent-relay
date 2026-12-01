# Agent Relay: UI/UX and fixes plan (30 Nov 2026)

Made by the app's own Plan tab ("Review this app's design"): Claude wrote the findings, Codex, GitHub Copilot and OpenCode reviewed them for two rounds
(run `20261130-182847-e73d`). The round limit was reached with 3 reviewers still asking for changes; their last points are in section 6 and are NOT yet merged
into the findings below. The reviewers could not see the screen, so rows marked 👁 need a look at the running app. Nothing here is built yet.

# Agent Relay: design review, round 2 (draft)

How to read this:
- Line numbers refer to `index.html` unless another file is named.
- Effort: S = under 1 hour, M = up to 1 day, L = more than 1 day.
- 👁 marks a judgement that needs someone to look at the running app. I worked only from the source files and the page's own measurements (`ui-snapshot.md`, dark theme, 1024×768), which I treat as facts. The snapshot lists controls per tab, so it does not show what is visible together on screen or what fits in the first viewport.
- The server code is not in the pack. Rows that depend on it say "needs server code", and their fixes start with a check or a measurement.

## 1. What works well (keep these when fixing)

1. **Warnings before costly or risky actions are in plain words.**
   - Every confirmation says what will happen: "Turn off phone access? Paired phones stay paired…" and "Switch projects? Your tasks are saved…".
   - `RelayDialog` (`dialogs.js`) puts focus back on the button that opened it.
   - AI cost is stated before you spend it: "Check access (uses 1 AI call)" (:846), and on the Plan tab "About 4 to 8 AI calls… They count against each AI's usage limit" (`council.js:43`).
   - The phone asks before Stop, Allow/Deny and sign-off (`phone.html:179-181`).
2. **Permission requests are safe by default.**
   - The desktop card names the risk ("These files may contain passwords, keys or tokens…", :874).
   - The phone shows the server's reason and the file names for each request (`phone.html:147-148`).
   - "Let the judge decide about secret-looking files" is off by default and carries a warning (:1065).
   - The browser tab title shows how many requests are waiting (:878).
3. **Progress is honest.** "taking longer than usual (typically 2:49)" and "No test output for … A test may be stuck" (:905, :919) tell the owner when something is off. The bar never claims 100% (:173).
4. **The phone page is built for a phone:**
   - 44 px buttons (`phone.html:39`) and safe-area padding
   - an offline card that says when the last update was (`phone.html:117-123`)
   - phones that can only watch, not act
5. **Accessibility basics pass in the measurements:**
   - 0 controls without a name and 0 contrast failures in dark mode (measured)
   - a visible focus ring (:41)
   - one screen-reader message per state change (:899)
   - `prefers-reduced-motion` respected for the progress bar
6. **Screen recording for reviews is opt-in.** Recording starts only when you press Record. Clips stay on the local server, and the app warns before you leave with an unsaved clip (`review.js:124`).

Checked and fine (measured): at 375 px and 768 px no tab scrolls sideways. The wide "Provider calls" table (484 px) scrolls inside its own box. No inputs are missing labels apart from U27.

## 2. Findings

| ID | Severity | Where | What is wrong | Who it hurts and why | Fix | Effort |
|---|---|---|---|---|---|---|
| U1 | blocker | Overview › "Needs your decision" card: `#reqbox` note box and Accept/Deny (:877-889, redrawn by `tick()` :955 every 3 s from :1142) | The whole card is rebuilt every 3 seconds. Anything typed in "Note for the AI (optional)" disappears, and keyboard focus jumps off the button. | The owner answering a permission request loses the note mid-sentence. They may press Accept with no note, or give up. | Rebuild `#reqbox` only when the list of pending request ids changes (compare a joined id string). Keep note values in a map keyed by request id. | S |
| U2 | major | Tasks tab label "Tasks (51 to review)" (:738); Overview "Needs you 51" (:736); chip "Needs your review 14" (`catOf` :740, chips :760); "97 done" vs chip "Done 99"; phone "Waiting for your review" (`s.review`) | Three different answers to "how much is waiting for me?", with no label saying what each counts. The Needs-you list starts "T59 T57…", but neither task is in the 14 rows. The 51 may include tasks approved here and waiting for sign-off on the board (needs server code). | The owner can't tell whether 14 or 51 tasks need them, or what to do with the other 37. | First define the states (owner question 1). Then one server count per state, used everywhere, each with its meaning and next action: "Needs your review (14): open and approve", "Approved here, waiting for board sign-off (37): sign off on the board". Do not merge distinct states into one total. See B1. | M |
| U3 | major | Phone › "Asking permission" (`phone.html:145-150`, confirm :180); desktop green Accept (:887) | The phone shows the server's `why` and file names, but nothing guarantees the explicit risk and destination wording the desktop shows ("may contain passwords…", "uploads to your online copy"). Its confirmation is generic: "Allow this request?". On both pages, Allow/Accept for secret files and push is the green main button. | An owner on a phone can approve committing secret-looking files, or a push, without being told the consequence. Fixing it afterwards is costly: a rewrite of history and rotating any leaked keys, or a public push others may already have pulled. | Move the request wording (title, risk, consequence, yes, no) to the server and send it in `/api/phone/summary`, so both pages show the same text. For `commit-sensitive` and `push`, the confirmation names the consequence ("Allow saving 3 files that may contain keys? Removing them later means rewriting history."). Style both buttons neutrally for these types instead of making either one green. Check: send one of each request type end to end and compare phone and desktop (needs server code). | S |
| U4 | major | Phone › "Looks good" (`phone.html:155`, confirm :181); desktop evidence only on `/digest` | The phone asks "Approve T15? This records your sign-off." but shows no evidence (clip, screenshot, test result). | Approval means "I checked this". On the phone, nothing can be checked, so it records a sign-off nobody made. | Short term: add "See evidence" for each task, linking to `/digest#c-ID`, and rename the button "Approve". First check in the running app that each `#c-ID` opens the right task with its evidence. Long term: see B2. | S |
| U5 | major | Desktop header pill (`tick()` catch :955) | If the app's server stops answering, only the pill changes to "NO DATA". Progress, "round done in about" and the usage bars stay on screen as if live, and Accept/Deny, Start/Stop still work as buttons. | The owner sees a confident, out-of-date picture and may act on it. | On failure, show a banner: "Can't reach Relay since 6:21 PM. Numbers below are from then." Fade the cards and disable action buttons until a refresh succeeds. Replace the header clock (:1142) with "Updated 3 s ago". | S |
| U6 | major | Now card "round done in about 0:44" (:918) and chip "→ Reviewing (in about 0:44)" (:951); `fmt` uses `Math.abs` (:168) | `Math.abs` shows a negative time left as positive. "check 127 of about 74" counts past its own total. The snapshot also shows the phase at "elapsed 6:56 / typically 2:49" while the round still says "0:44" left; whether these contradict depends on how the server defines the two estimates (needs server code). | The owner plans around a finish time that may already have passed. | Drop `Math.abs` for time left. When it is 0 or less, show "running late, no estimate". Once checks pass the total, show "check 127 (usually about 74)". Before changing the round wording, confirm what the phase and round estimates mean. | S |
| U7 | major | Phone › Now "about X left" (`phone.html:64,141`) | The phone's `fmt` clamps to 0, so an overrunning step shows "about 0s left" indefinitely. | On the phone, the relay looks stuck at "0s". | When time left is 0 or less, show "taking longer than usual" (the same wording as desktop). | S |
| U8 | major | Overview › `<details class="technical-details" open>` (:124) | Technical details are open by default. Four AI usage cards, a log and the call table (25 of the 30 Overview controls) come before "Needs you" in the page. The page is about 1800 px tall. | The owner may have to scroll past jargon ("Checkpoint: testing", "dispatcher · claude-opus-5-5") to find what needs them. 👁 DOM order is not visual order. Check the first viewport at 1024×768 with details open and closed. | Remove `open` and remember the choice in `localStorage`. Card order: Needs your decision → Now → Needs you → Done/Broke → Next in line → Technical details. | S |
| U9 | major | Tab bar: "Approve task retry" `#btnretry`, "Create isolated workspace" `#btnworktree`, "Enable desktop notifications" (:105) | These are always shown and always enabled, next to the tabs. "Approve task retry" resets the call and failure limits (more AI spend) even when nothing is blocked. "Isolated workspace" is git jargon. | The owner can't tell what they do, and can spend AI usage by mistake. | Show retry only when the relay is blocked, inside the Now card next to the reason, labelled "Let the AI try this task again". Move the workspace and notifications buttons to AIs & settings › Advanced, with one sentence each. | S |
| U10 | major | Overview › "Work mode" chips (:120, click handler :981) | One click switches to "In parallel" (several AIs at once) with no confirmation. | Doing this by accident multiplies AI usage. | Keep the chips beside the current run, so the mode stays visible. Before switching to parallel, confirm: "Several AIs will work at once and use their limits faster." Revisit placement after owner question 4. | S |
| U11 | major | Phone › "Start relay" (`phone.html:178`) | Start runs with one tap and no confirmation. Stop does ask. | A stray tap in a pocket starts paid AI work for hours. | Confirm: "Start the relay? It uses AI calls until the tasks are done or need you." | S |
| U12 | major | Header `#btnstop`/`#btnstart` (:93) and Now card `#ov-stop`/`#ov-start` (:118); confirmation text :1134 vs `phone.html:179` | On Overview, two "Stop relay" buttons (and two "Start relay") are shown at once: :246 copies the header buttons' visibility to the Now-card ones. The snapshot's Overview list shows only one because it leaves out header controls (it also leaves out the always-visible "Quit app"). The desktop confirmation says "Your work stays in the project". The phone says "The task being built is interrupted". | Two buttons suggest two different actions, and the desktop text hides the real cost of stopping. | Use one text on both: "Stop now? The task being built (T114) is interrupted. Finished work is kept." Keep one pair: the header one is visible on every tab, and the Now-card one sits beside its consequence. Choose after owner question 5. | S |
| U13 | major | AIs & settings › Save (:1087-1088 vs :1054) | `saveSettings` writes "✓ saved", then `loadSettings()` immediately overwrites `#setmsg`. | The owner never sees that the save worked, and may save again or doubt it. | Show the success message after the reload finishes (or in `#setnote`), and clear "Unsaved changes". | S |
| U14 | major | Start-up `boot()` (:216-234, called :1144) | There is no error handling. If `/api/env` or `/api/wizard` fails, the splash hides after 20 s and leaves a header over a blank page. | The owner sees an empty app and doesn't know what to do. | Catch the error. Show a card "Relay's helper isn't answering" with a Retry button and a hint (restart the app). | S |
| U15 | major | Polling (`tick()` :955 every 3 s, :1142) | Each tick sends two requests, and nothing stops a new tick before the last one finishes, so slow responses pile up. A reported cause is that `/api/state` lists processes through PowerShell (needs server code). | The app feels sluggish, the numbers lag, and the computer works harder for nothing. | Client, now: only one tick at a time (`if(busy)return`). Server, after measuring: time `/api/state` under load. If the process list is the slow part, track the relay's own PIDs (pid file or job object) and cache for 10 to 15 s. See B5. | S + M |
| U16 | major | Phone header pill (`phone.html:135`) | The phone has only "running" or "stopped". The desktop also has WAITING (usage limit or idle). | When the relay is waiting for AI limits, the phone says "running". The owner thinks work is happening. | Send the phase type and show "waiting: AI limits, resumes about 8:10 PM". | S |
| U17 | minor | Technical details › Provider calls table (:989) | The table is rebuilt every 3 s, so an opened "6 changed files" list closes again by itself. | Anyone inspecting what an AI changed loses their place. | Rebuild only when the last call's id or end time changes. | S |
| U18 | minor | Overview › Needs you queue "T59 T57 T73 …" (:952) | The task numbers are plain text with no titles. | The owner can't tell which task is which, or tap through to one. | Show up to 5 as links to `/digest#c-ID` with titles, then "+ N more". | S |
| U19 | minor | Overview › Next in line: "follows the setting" on every row (:731) and the note "the real order can differ from this list" (:733) | Repeated jargon, and the card admits it may be wrong. | It adds noise and lowers trust in the whole page. | Hide the AI text when it is the default. In board mode, title the card "Not started yet (by number)" and drop the note. | S |
| U20 | minor | Tasks › progress cell "71%" "5/7" (:630) | "5/7" is not explained. | The owner can't tell what is done and what is missing. | Show "5 of 7 checks passed" (with a matching `aria-label`), or a tooltip that lists the checks. | S |
| U21 | minor | Tasks › chip "In progress 59" (:760) | It counts every task with some progress, while only one is actually being built. | 59 "in progress" suggests a lot of activity that isn't happening. | Rename it "Started" and add a separate "Building now (1)". | S |
| U22 | minor | Text at 11 px: `.tag` (:51), `.badge` status (:82), the reset line and backup detail (inline `font-size:11px` :939, :943), footer `.by` (:60) | The status badge "needs your review" and the usage reset times are 11 px. | Hard to read on a laptop at arm's length, and for older eyes. | Minimum 12 px for badges and 13 px for any sentence. Remove the inline 11 px. | S |
| U23 | minor | Light theme: `--warn #b26a00` (:7); footer `.by` text `#8b949e` (:60) | Estimated from the CSS colours, not measured: about 4.2:1 on white and 3.9:1 on the page background for warnings, and about 2.9:1 for the footer. AA needs 4.5:1. | "Unsaved changes" and other warnings may be faint in light mode. | First re-run the snapshot in light mode, including warning states. For any pair below 4.5:1, darken the light `--warn` (about `#8a5300`) and make `.by` use `var(--mute)`. | S |
| U24 | minor | Small targets (measured control bounds): "View Claude plan usage" 126×16, `summary` rows 21 px high, checkboxes 13×13 ("Show AI assignments", backups, Plan reviewers) | The snapshot counts 25 Overview controls under 24×24 px. It measures the control, not a wrapping `<label>`, so the checkboxes may have a larger click area. | Owners on a tablet or touch laptop may mis-tap. | Check each target's full click area (label included) in the rendered page. Fix those under 24 px high: `summary` and links at least 32 px high with padding (44 px under 640 px width); checkboxes 18 px if their label isn't clickable. | S |
| U25 | minor | Times everywhere: "elapsed 6:56", "resets in 1:46:56", "resets at 10:10 PM", Done list "18:20" vs log "6:20:52 PM" | "6:56" could mean minutes or hours. Some resets say "at" and some say "in". The page mixes 24-hour and 12-hour clocks. | Numbers are slow to read and easy to misread. | One helper for durations ("6 min 56 s", "1 h 47 min") and one for clock times. Write resets as "at 8:07 PM (in 1 h 47 min)". | S |
| U26 | minor | AIs & settings: "Dispatcher (picks tasks)", "Cleaner (optional)", ids "copilot opencode codex", the heading "SETTINGS: WHO DOES WHAT (APPLIES FROM…)", the OpenCode backup list of 100+ models (:1057-1062) | Engineer wording, and a dropdown too long to scan. | The owner can't safely change who does what. | Use plain role names ("Picks the next task", "Builds", "Checks the work", "Tidies up") and display names. Show free and recommended models first, then "Show all models". | M |
| U27 | minor | AIs & settings › Add another AI: `#ca_name`, `#ca_bin` (:309) | Placeholder only, no label (measured). | Screen readers announce nothing useful, and the hint disappears once you start typing. | Add visible `<label>`s "Name" and "Command". | S |
| U28 | minor | Tasks › "Show AI assignments" selects (:648) | Each change saves at once. On Windows, the arrow keys on a focused select change its value. | A task's model can change silently, possibly to an expensive one. | Save after confirmation, or show "T15 will use X · Undo". | S |
| U29 | minor | Setup step 2: "Create project" vs "Advanced setup" (:350) | The main feature (an AI writes the plan and tasks) is hidden under "Advanced". | A first-time owner creates an empty list and doesn't know what to do next. | Offer two plain choices: "Let an AI plan it with me (recommended)" and "Start with an empty task list". | S |
| U30 | minor | Overview › "Review work" `href="/digest"` (:135) | It opens in the same window. The pack doesn't show whether `/digest` has a way back (👁). | The owner may get stuck on the review page. | Make sure `/digest` has "← Back to dashboard", or open it in a panel (B2). | S |
| U31 | minor | Phone › "… and N more on the computer" (`phone.html:156`); no "last updated" while online | With 51 waiting, 36 can't be seen on the phone. There is no sign of how fresh the data is. | Away from home, the owner can't work through the queue. | Add a "Show 15 more" button and "Updated 6:21 PM" under the header (the same wording as desktop, U5). | S |
| U32 | minor | Plan tab › "One more round" (`council.js:109`) | It starts more AI calls without saying how many. | Unplanned AI spend. | Label it "One more round (about N AI calls)" using `planCalls()`. | S |
| U39 | minor | Phone offline state (`offline()` `phone.html:117-123`, `refresh()` :125-129) | When a refresh fails, the offline card is added above the last render. The old requests and the Allow, Deny, Looks good and Start/Stop buttons stay enabled. | While offline the tap just fails, but on a flaky connection it can go through on a request or task list that is out of date. | Mark the old content "From 6:21 PM, may be out of date", fade it, and disable action buttons until a refresh succeeds. | S |
| U40 | minor | Phone › "Needs changes" (`act()` `phone.html:182`) | Feedback is collected with the browser's one-line `prompt()`, which hides the task and has no room for detail. | The owner writes short, vague feedback, or gives up and does it at the computer. | Open an in-page sheet with the task title, a multi-line `<textarea>` with a visible label, and Send / Cancel buttons. | S |
| U33 | polish | Plan tab › Earlier runs "Nov 27 03:57 PM" (`council.js:124`) | The button names only a date. The outcome is cut mid-word: "their points ar". | It's hard to pick the right run. | Name the run type and goal. Cut text at a word boundary and add "…". | S |
| U34 | polish | Overview › "Skip baseline", "Idle chores", "Checkpoint: testing · T114" | Jargon on the main screen. | Slows reading. | Write "Skip the first full test run". Move "Idle chores" into Technical details. | S |
| U35 | polish | Phone › "Recent" (`phone.html:166-168`) | All done items are listed first, then all broken ones, instead of by time. | The order of events is hidden. | Merge the two lists and sort by time. | S |
| U36 | polish | Motion: `.dot.on` pulse (:28), splash animations; spinner `role=status` re-inserted every 3 s (:176) | The pulse ignores reduced motion. The spinner may be announced again each tick. | Users sensitive to motion, and screen-reader users. | Add both to the `prefers-reduced-motion` block. Remove `role` from the spinner (`#live` already announces state). | S |
| U37 | polish | `.cols`/`.grid2` `minmax(340px,1fr)` (:64, :77) | Fits at 375 px (measured) but overflows on 320 px screens. | Small phones opening the desktop page. | Use `minmax(min(340px,100%),1fr)`. | S |
| U38 | polish | Settings › Save is a plain button (:157) | Nothing marks it as the main action, and it is enabled when nothing has changed. | Small. Unsaved edits go unnoticed. | Style it as the main button (`pri`). Disable it until a change is made. | S |

👁 Needs a look on the running app (1024×768, light and dark):
- whether the striped, backwards-running progress bar (:21) feels calm or distracts from the status
- the first viewport of the Overview, with Technical details open and closed (U8, B3)
- the full click area of small controls (U24)

## 3. Quick wins (each under an hour, built one at a time)

- **Q1 · Don't lose input (U1, U17).** Redraw the request card and the call table only when their data changes.
- **Q2 · Honest times (U6, U7, U25).** Remove `Math.abs`. Handle overruns on desktop and phone. Add one duration helper and one clock-time helper.
- **Q3 · Stale data (U5, U14, U39, and U31's "Updated" line).** A "Can't reach Relay since …" banner on desktop and phone, "Updated N s ago", actions disabled while stale, and a boot error card with Retry.
- **Q4 · Safety confirmations (U3, U10, U11, U12).** Consequence-naming confirmations for secret files and push, with neutral buttons. Confirm parallel mode and phone Start. One honest Stop text.
- **Q5 · Calm Overview (U8, U9, U18, U19, U34).** Collapse technical details and reorder the cards. Show retry only when blocked. Move workspace and notifications to settings. Link the queued tasks.
- **Q6 · Settings feedback (U13, U27, U38, U28).** A visible saved message, labels, a primary Save, and safe per-task selects.
- **Q7 · Readability (U22, U23, U24, U36, U37).** Minimum font sizes, then measure light mode and touch targets and fix what fails, reduced motion, small-phone grid.
- **Q8 · Phone polish (U4 short term, U16, U31's "Show more", U35, U40).** An evidence link, a "waiting" state, "Show more", the Recent list in time order, and a proper feedback form.
- **Q9 · Wording (U20, U21, U29, U30, U32, U33).** Explain checks, rename "In progress", show the plan-first choice in setup, a back link from `/digest`, cost on "One more round", and clearer run names.

## 4. Bigger changes

- **B1 · One source of truth for task states and counts (U2).**
  - Agree the state list with the owner first (question 1).
  - The server returns `counts` per state (for example needs review, approved here awaiting board sign-off, building, started, not started, done), plus the task ids, a one-line meaning and the next action for each.
  - The tab label, the Needs-you card, the phone and the chips all read the same object and show the meaning next to the number.
  - Add a test that the counts add up to the task total and match the chip filters.
  - Needs server code. Effort M.
- **B2 · An evidence viewer inside the app and on the phone (U4, U30, U40).**
  - Sketch: clicking "Review task" opens a side panel (desktop) or a full-screen sheet (phone) showing:
    - the task title and what to try
    - the reviewer's verdict and notes
    - test results (checks passed / total)
    - clips and screenshots
    - "Approve" and "Needs changes…" (with the multi-line form) at the bottom
  - What already exists: `clipFigure()` and `/api/artifact` in `review.js` already play clips.
  - On the phone, a `<video src>` can't send the `Authorization: Bearer` header that `api()` uses. The server must issue short-lived signed URLs, or the phone fetches each clip to a blob first.
  - Screenshots need the same handling.
  - Effort L.
- **B3 · An Overview built around "do I need to act?"**
  - Sketch: one status sentence at the top, e.g. "Running T114 · testing · 3 tasks need you · nothing broke". Below it, from top to bottom:
    - action cards (decisions, reviews)
    - Now
    - Today (done / broke)
    - Coming up
    - Technical details, collapsed
  - Target: the number of decisions waiting and the next action are visible without scrolling. Everything else may sit below the fold. Don't cram the page to fit.
  - Builds on Q5. 👁 Check on screen. Effort M.
- **B4 · Settings in two layers (U26).**
  - "Basic" holds one row per role with plain names, "Ask me / AI judge", phones and notifications.
  - "Advanced" holds backups, backup models, capabilities, limits, workspace, and "Add another AI".
  - Effort M.
- **B5 · Lighter polling and process tracking (U15).**
  - Start by profiling `/api/state` with slow responses. Build only what the numbers justify.
  - One `/api/state` call returns everything the dashboard needs (instead of separate state and wizard calls).
  - The server tracks its own child PIDs and caches the result.
  - Optionally, server-sent events instead of 3 s polling.
  - Needs server code. Effort M–L.
- **B6 · Packaging and updates (not in the pack).** The page only shows "Update Relay" for a project's runner and a version button. Write down how the app itself updates (installer, auto-update, rollback) before designing an in-app "Update available" notice. Effort unknown.

- **B7 · Spec-driven project setup (idea from the "Claude Code project structure" post, 1 Dec 2026).**
  - What the post shows: AI coding tools work better from a small, well-organised set of files in the project than from longer prompts. In plain words:
    - `CLAUDE.md` / `AGENTS.md`: the short brief every session starts from (what the project is, the commands, the conventions; under about 200 lines). `AGENTS.md` is the same idea for Codex, Cursor and Copilot.
    - `.claude/settings.json`: what the AI may and may not do (permissions, hooks, environment). `settings.local.json` holds personal overrides and is not shared.
    - `.claude/rules/`: small files by topic (code style, testing, API design), optionally limited to some paths.
    - `.claude/skills/`: a folder per repeatable job (for example `deploy/`) with a `SKILL.md`; loaded only when the task needs it.
    - `.claude/agents/`: specialist helpers (a code reviewer, a security auditor), each with its own role and tools.
    - `.claude/hooks/`: scripts that run on events, for example blocking an unsafe command or formatting after an edit.
    - `.mcp.json`: connections to outside tools (GitHub, Slack, databases), shared through git.
  - Why it fits here: Agent Relay already works this way in part. Project X has an `AGENTS.md`, `docs/SPEC.md`, per-task files and a relay rule set. What is missing is one place that shows the whole setup, says what each file does, and lets the owner change the design without hand-editing files.
  - Sketch (spec first, then files):
    1. The Plan tab gets a "Project setup" step. The council writes a short setup spec: the brief, the rules worth having, the specialist helpers, the hooks and the tool connections. It is a plan like the others: reviewers critique it, rounds are kept, the owner edits it.
    2. A "Project setup" page lists the folder tree above with a status for each file: present, missing or out of date, plus one line saying what it does.
    3. "Apply" writes the agreed files into the project on a branch. The owner reviews the diff first. Nothing is written without that.
    4. The same spec drives all three tools: one source, with `AGENTS.md` for Codex, Copilot and OpenCode and `CLAUDE.md` importing it for Claude.
  - Guard rails: never overwrite an existing file without showing the diff; secrets stay out of the shared files (local settings only); hooks are proposed but never switched on silently, because a hook runs commands.
  - Open choice for the owner: start with the read-only "what do I have and what is missing" page (about half a day, no risk), or go straight to the council writing the spec and Apply (about 2 days).
  - Needs server code and a Plan-tab change. Effort M for the read-only page, L for the full flow.

Suggested build order: Q1 → Q4 → Q3 → Q2 → B1 → Q5 → Q8 → B2 → B7 (read-only page first) → the rest.

## 5. Questions for the owner

1. Some tasks are approved here but still waiting for sign-off on the task board. Should they count as "waiting for you", or only tasks you haven't looked at yet? What other task states do you think in?
2. Should approving from the phone require opening the evidence first, or is a quick "Approve" fine for small tasks?
3. Which evidence do you actually look at: video clips, screenshots, test results or the reviewer's notes? This decides what B2 shows first.
4. Do you change "One task at a time / In parallel" often, or set it once? (This decides whether it stays on the Overview.)
5. Should "Stop relay" stay in the top bar on every tab, or only on the Overview?
6. Which permission requests worry you most: secret-looking files, pushes, or others? These get the consequence-naming confirmation first.
7. How do you install and update the app today, and do you want it to update itself?


## 6. Reviewers' open points after round 2 (not yet merged into the plan)

**OpenCode (12 changes)**
- Missing: the dashboard has no doctype or charset (quirks mode risk); the permission note input has no label; arriving permission requests are not announced to screen readers (`#reqbox` is not a live region, `#setmsg` neither); failed actions fail silently because `post()` throws and callers never catch it; the phone rebuilds the whole page every 5 s (loses focus, taps can miss); the periodic redraw also destroys text selections in the Done/Broke lists, event log and provider cards; the splash leaves the page keyboard-reachable for up to 20 s; the phone's Looks good / Needs changes buttons have no task in their accessible name.
- Ideas: split Technical details into "AI usage" (keep beside Now) and the rest (collapsed); keep the header clock and add "Updated 3 s ago" beside it; one confirmation descriptor served with each item and reused by desktop and phone; a naive `if(busy)return` would drop the refresh after Accept/Stop, so let action-triggered ticks bypass it; pause desktop polling while the tab is hidden; reserve green for safe actions (Start relay and Allow are green today); open `/digest` in a new tab as the cheap fix for U30.
- Disagree: U13, U7 and U9 should be minor, not major; do not replace the header clock (U5).

**Codex (4 changes)**
- Disabling buttons after a failed refresh does not cover an action sent just before; add a freshness token to approve/deny/stop and let the server reject stale actions.
- U1 should compare request content, not only ids (a request's reason or files can change under the same id); use keyed rows.
- U3: return structured impact fields (files, destination, reversibility) and render the warning from them on both clients.
- U24: keep 24 px as the check, call 44 px a touch target, check spacing and label click areas. U4: a link to evidence is not proof it was looked at; B2 is required for phone approval, or phone approval stays off until evidence can be viewed.

**GitHub Copilot (1 change)**
- Phone `act()` (phone.html, about lines 187-189): after the owner confirms "unfinished work", the retry sends only `{ saveAside: true }` and drops the original task/request id and decision. Merge the original payload and test both flows. Possible real bug.

**Still to look at on the running app (all three):** the Overview's first viewport at 1024×768 with Technical details open and closed; light-theme contrast with warning states; real click areas of small controls; `/digest#c-ID` links on a phone; the stripes' effect on readability.

## 7. Already done in PR #17 (not in the findings above, which were written from its source)
Skip baseline button, ease-in progress bar with spinner and backwards stripes, Stop relay and Start relay at the top right of the Now card.
