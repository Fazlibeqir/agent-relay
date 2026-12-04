# RTK output evaluation on Windows

RTK 1.3.0 reduced verbose passing-test output by 97.6% and Git history by 62.5%. Its generic test wrapper omitted the failed test name, assertion values and failure message from the output delivered to the caller. This evaluation does not approve automatic use in Relay's test or repair flow.

The open-source Windows archive matched upstream checksums.txt. No global agent hooks were installed.

## Results

These are output-byte reductions against Agent Relay commit 953f55f. Billed-token costs, subscription savings and completed-agent-task quality were not measured.

| Command | Raw bytes | RTK bytes | Reduction |
| --- | ---: | ---: | ---: |
| Real council tests | 126 | 121 | 4.0% |
| Synthetic 100-test verbose pass | 5305 | 127 | 97.6% |
| Synthetic failing receiver test | 840 | 184 | 78.1% |
| Git log, 20 commits | 10121 | 3793 | 62.5% |
| Git status | 263 | 64 | 75.7% |
| Git diff | 14059 | 14034 | 0.2% |

All six exit codes matched. A separate missing-program trial returned 127 through RTK. The initial real council test output grew from 121 to 204 bytes. Wrapper state, timing and checkout state affect the numbers.

RTK provided a recall command for the failure. It recovered the missing traceback and assertion locally. Adoption would require ensuring the repair agent receives full failures and that recall remains available across restarts and PCs.

## Reproduce

Run Python tools/benchmark_rtk.py with --rtk pointing to RTK 1.3.0 and --out pointing to a local evidence folder. Python and Git must be available. The script runs real council tests, temporary fixtures and read-only Git commands, then writes raw output, filtered output and results.json. Full logs may contain personal paths and Git identities. Inspect them before sharing.

A completed benchmark exits zero even when its generic_test_filter_accepted field is false. Inspect that field and the individual findings.

## Next experiment

Limit any future integration to successful verbose output, retain original logs and exit status, and send full failure evidence to the reviewer. Compare Git's own compact flags as a baseline. Compare representative completed tasks with the same models before claiming cost savings.

TokenEconomizer and pxpipe were evaluated separately afterward; see [their Windows trial](CONTEXT-TOOLS-WINDOWS.md). Neither is enabled in Relay.

Upstream sources

- https://github.com/rtk-ai/rtk
- https://github.com/rtk-ai/rtk/releases/tag/v1.3.0

