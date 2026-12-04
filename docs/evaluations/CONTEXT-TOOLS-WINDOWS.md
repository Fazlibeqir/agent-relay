# TokenEconomizer and pxpipe Windows trials

Evaluated on 4 December 2026 against Agent Relay base `953f55f`. Both tools stayed in isolated local directories. Relay dependencies, agent hooks, model selection and proxy settings were not changed. No live model requests or billed-token comparisons were made.

## Decision

Keep both experimental. TokenEconomizer's offline learning works, but the installed agent versions are outside its published support range. pxpipe rejects the tested Sonnet model and has not demonstrated exact reading of compressed logs in this trial. Neither should be enabled automatically in Relay.

## TokenEconomizer

Source: Microsoft/TokenEconomizer commit `7993da53b42288263e2837c96707a2fc30f90066` (package version 0.1.0). The runtime declares no third-party Python dependencies; pytest was installed in an isolated virtual environment for these checks.

| Check | Result |
| --- | --- |
| CLI help | Exit 0 |
| Windows launcher, process spawning, runner summaries, status explanations, tool-pruning measurement tests | 73 passed, exit 0 |
| Four synthetic Codex transcripts | Learned that `bundle exec rake test` replaces an unavailable `rake test` |
| Learning optimizer tokens | 0; this example uses the offline fact distiller |
| Live hook delivery, task quality and usage savings | Not measured |

The synthetic Ruby commands were transcript fixtures, not commands run in Agent Relay. This verifies the learner's behavior without claiming Relay has that environment problem. Tool-pruning measurement tests use mocked provider responses; they do not demonstrate real savings.

Installed Claude Code is 2.1.330; the pinned README supports 2.1.300–2.1.329. Installed Codex CLI is 0.142.2; the README supports 0.153.1–0.171.0. Hook support existing in older Codex versions does not make those versions supported by this plugin.

An expanded run inside the execution sandbox had three failures caused by denied Git Bash startup and temporary-file renames. The final run outside that sandbox, using a workspace-local temp directory, passed all 73 selected tests. This is a selected test set, not the complete upstream suite.

Before adoption: verify hooks with supported CLI versions in a disposable project, check whether a learned fact actually reaches the next model session, and compare representative tasks with and without the plugin. Tool pruning must preserve the tools required for building, testing, repository access and review evidence.

## pxpipe

Source checkout: teamchong/pxpipe commit `7de7a6b89f1a957038dc20370bc495f0137978b0`. Executed package: `pxpipe-proxy@0.18.4`, installed separately with lifecycle scripts disabled. The source checkout required sparse checkout on Windows because of long filenames. The development dependency installation was blocked by pnpm's release-age policy; the policy was left intact. The published runtime package installed successfully.

| Check | Result |
| --- | --- |
| 120 synthetic log records, 14,429 characters | One 1568 × 488 PNG, 18,058 bytes; renderer reports zero dropped characters |
| Albanian and Macedonian text, 86 characters | One 458 × 18 PNG, 568 bytes; renderer reports zero dropped characters |
| `claude-sonnet-5-5` request | Unchanged: `unsupported_model` |
| `claude-opus-4-5` request | Unchanged: `unsupported_model` |
| `claude-fable-5` request | Compression applied locally; no request sent to a provider |
| Fable token estimate from the library | 7,580 text tokens versus 986 image tokens |
| Fable serialized request size | Increased from 16,902 to 27,700 bytes |
| Model reading accuracy, provider acceptance and actual billing | Not measured |

The token numbers are the library's estimate, not billed measurements. Zero dropped characters means the renderer did not truncate its input; it does not prove that an AI reads IDs, assertions, code or multilingual text correctly. The multilingual image was visually inspected. The Fable model name is a library test case here, not evidence that this account can use that model.

Before adoption: test exact task IDs, failure messages, code indentation and multilingual text against an uncompressed control using a supported model. Keep raw text available and verify cache behavior and real usage before changing Relay's request path.

## Reproduce

Use disposable checkouts and dependency directories. Do not register either plugin with a normal agent configuration for this offline trial.

TokenEconomizer, from the Relay checkout (PowerShell; replace source and environment paths):

```powershell
python tools/evaluate_tokeneconomizer.py --source C:/Trials/TokenEconomizer --out C:/Trials/results/learning.json
```

From the pinned TokenEconomizer checkout, using an environment with pytest:

```powershell
python -m pytest tests/test_windows_launcher.py tests/test_winspawn.py tests/test_observe_runner_summaries.py tests/test_status_explain.py tests/test_toolcheck_measure.py -o addopts= --tb=short -q
```

For pxpipe, create a separate package directory and install `pxpipe-proxy@0.18.4` with `pnpm add --save-exact --ignore-scripts pxpipe-proxy@0.18.4`. Copy `tools/evaluate_pxpipe.mjs` into that directory so Node resolves the isolated dependency, then run:

```powershell
node evaluate_pxpipe.mjs C:/Trials/results/pxpipe
```

Committed outputs: [learning result](context-tools/tokeneconomizer-learning.json), [pxpipe results](context-tools/pxpipe-results.json), [selected test output](context-tools/tokeneconomizer-tests.txt), and [multilingual rendering](context-tools/languages-0.png).

Pinned primary sources:

- [TokenEconomizer README and support range](https://github.com/microsoft/TokenEconomizer/blob/7993da53b42288263e2837c96707a2fc30f90066/README.md)
- [pxpipe source README](https://github.com/teamchong/pxpipe/blob/7de7a6b89f1a957038dc20370bc495f0137978b0/README.md)
