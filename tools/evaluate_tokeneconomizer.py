"""Offline learning trial against a separately checked-out TokenEconomizer."""
import argparse
import json
from pathlib import Path
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source.resolve()))
    from tokeneconomizer.microskills import EnvFactsDistiller, observe

    distiller = EnvFactsDistiller("relay/synthetic-fixture", vocab=observe.GENERIC)
    with tempfile.TemporaryDirectory() as folder:
        for index in range(4):
            items = [
                {"type": "file_change", "changes": [{"path": f"lib/m{index}.rb", "kind": "update"}]},
                {"type": "command_execution", "command": "rake test",
                 "aggregated_output": "bash: rake: command not found", "exit_code": 127},
                {"type": "command_execution", "command": "bundle exec rake test",
                 "aggregated_output": "3 runs, 3 assertions, 0 failures, 0 errors, 0 skips\n",
                 "exit_code": 0},
            ]
            transcript = Path(folder) / f"session-{index}.jsonl"
            transcript.write_text("\n".join(json.dumps({"type": "item.completed", "item": {
                "id": f"i{i}", "status": "completed", **item}})
                for i, item in enumerate(items)), encoding="utf-8")
            distiller.render()
            distiller.update(str(transcript), iid=f"fixture-{index}", resolved=True)
    repairs = [fact for fact in distiller.facts.values() if fact.family == "form_repair"]
    learned = distiller.render()
    passed = (len(repairs) == 1 and repairs[0].params["a"] == "rake test"
              and repairs[0].working_form().startswith("bundle ") and "bundle" in learned)
    result = {"fixture": "four synthetic Codex transcripts; no commands executed",
              "learned_command_repair": passed, "rendered_fact": learned,
              "optimizer_tokens": distiller.opt_tokens,
              "live_hook_or_cost_savings_verified": False}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
