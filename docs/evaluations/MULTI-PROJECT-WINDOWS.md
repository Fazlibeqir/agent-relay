# Multiple project windows and scroll verification

4 December 2026, Windows source build based on `d5ad933` (Planning handoff fix).

## Behavior

- Open another project creates a separate native window and local engine, with an OS-assigned loopback port. The original window keeps its project. Both the navigation bar and File menu expose the action.
- Start and Stop remain explicit actions bound to that window's project. Opening a project never starts a worker. Existing workers are not stopped when opening another window.
- Window titles identify the project and follow selection changes.
- Polling skips overlapping refreshes and stale project responses. Updated sections preserve expanded details, editing state, focus and nested scroll positions. Unchanged sections keep their DOM nodes.

## QA summary

- **Happy path: passed.** Opened Project X in a native window, then used the new local open-window API to open the app's own project in another native window. Distinct project paths and engine ports were verified. Project X remained stopped, ready for Start, and was selected in front.
- **Existing work:** the app project's worker was already running from the older installed app process. Its process ancestry and log confirmed this. Opening the new window did not launch that worker. It was left running; the older dashboard window was closed after its replacement opened.
- **Scroll: passed in a real browser.** With changing permission and call data, page scroll remained at 1,700 px across more than two polling intervals. An expanded file list stayed open, a typed note was unchanged, and focus remained in that note. Replacing a long plan preserved outer scroll at 600 px and its document scroll at 650 px.
- **Console:** no related console errors or uncaught exceptions in the successful browser flows.
- **Automated checks:** 81 focused Windows tests passed across project windows, native runtime, menus, planning, progress and local task boards. Both inline dashboard JavaScript and the planning script passed syntax checks; the Git diff passed whitespace checks.
- **Coverage:** tests cover source and packaged launch arguments, distinct engine ports, missing folders, unsupported hosts, cancelled folder selection, project isolation, title changes and absence of automatic Start calls. Native windows were verified with real project folders. Folder-picker selection was simulated in browser QA.
- **Limits:** no new packaged release was made. Fedora native behavior and phone access across several desktop instances were not verified. The complete Relay suite was not run for this focused change.

The initial focused test run had seven failures because inherited Git configuration lacked `GIT_CONFIG_VALUE_0`. Clearing `GIT_CONFIG_*` only in the test process allowed the fixtures to initialize. This did not change Git's stored configuration.

## Repeat the browser checks

Open Technical details, Provider calls and one changed-files disclosure. Type a permission note, scroll below it and wait through multiple refreshes. Check the position, note, focus and open disclosures. In Plan, scroll within a long document and confirm a status refresh preserves both scrollbars. Open another project and confirm the original window still shows its original board; neither window should start work merely by opening.
