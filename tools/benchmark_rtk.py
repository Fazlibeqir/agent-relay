"""Compare RTK with raw read-only commands before enabling it in Relay."""
import argparse
import json
import pathlib
import subprocess
import sys
import tempfile


ROOT = pathlib.Path(__file__).resolve().parents[1]
FAILURE_MARKERS = (
    "test_receiver_scores",
    "no contact",
    "header and goal",
    "receiver never attempted the cross",
)


def run(arguments, cwd):
    result = subprocess.run(arguments, cwd=cwd, capture_output=True, timeout=120)
    return result.returncode, result.stdout + result.stderr


def compare(rtk, output):
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        fixture = pathlib.Path(folder)
        passing = fixture / "passing.py"
        passing.write_text(
            "import unittest\nclass Many(unittest.TestCase):\n    pass\n"
            "for i in range(100):\n"
            "    setattr(Many,'test_case_%03d'%i,lambda self:self.assertEqual(1+1,2))\n"
            "unittest.main(verbosity=2)\n", encoding="utf-8")
        failing = fixture / "failing.py"
        failing.write_text(
            "import unittest\nclass Bug(unittest.TestCase):\n"
            "    def test_receiver_scores(self):\n"
            "        self.assertEqual('no contact','header and goal',"
            "'receiver never attempted the cross')\n"
            "unittest.main(verbosity=2)\n", encoding="utf-8")
        commands = [
            ("council-tests", [sys.executable, "-B", "-m", "unittest", "discover",
                               "-s", "tests", "-p", "test_council.py"], "test"),
            ("verbose-passing-tests", [sys.executable, str(passing)], "test"),
            ("failing-test", [sys.executable, str(failing)], "test"),
            ("git-log", ["git", "log", "-20"], "git"),
            ("git-status", ["git", "status"], "git"),
            ("git-diff", ["git", "diff", "HEAD~1", "HEAD"], "git"),
        ]
        for name, arguments, kind in commands:
            wrapped = [rtk, *arguments] if kind == "git" else [rtk, "test", *arguments]
            raw_exit, raw = run(arguments, ROOT)
            rtk_exit, compressed = run(wrapped, ROOT)
            row = {
                "name": name, "raw_exit": raw_exit, "rtk_exit": rtk_exit,
                "raw_bytes": len(raw), "rtk_bytes": len(compressed),
                "reduction_percent": round(100 * (1 - len(compressed) / len(raw)), 1) if raw else 0,
                "exit_preserved": raw_exit == rtk_exit,
            }
            if name == "failing-test":
                row["failure_details_preserved"] = all(
                    marker.encode() in compressed for marker in FAILURE_MARKERS)
            rows.append(row)
            # Keep local full outputs for inspection. Temporary paths and personal Git metadata
            # can appear here, so only the numeric report belongs in a shared results file.
            for suffix, data in (("raw", raw), ("rtk", compressed)):
                (output / f"{name}-{suffix}.txt").write_bytes(data)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rtk", required=True, help="Path to the RTK executable")
    parser.add_argument("--out", type=pathlib.Path, required=True, help="Local evidence directory")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    version_exit, version = run([args.rtk, "--version"], ROOT)
    if version_exit:
        parser.error("RTK could not report its version")
    rows = compare(args.rtk, args.out)
    summary = {
        "rtk_version": version.decode(errors="replace").strip(),
        "git_commit": run(["git", "rev-parse", "HEAD"], ROOT)[1].decode().strip(),
        "measurement": "UTF-8/output bytes; no model calls or billed-token measurement",
        "generic_test_filter_accepted": all(
            row["exit_preserved"] and row.get("failure_details_preserved", True)
            for row in rows if row["name"] in ("council-tests", "verbose-passing-tests", "failing-test")),
        "results": rows,
    }
    (args.out / "results.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
