import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402


def task(tid, state, approved=False):
    return {"id": tid, "title": tid + " - title", "state": state, "completion": 10, "approved": approved, "rec": {}}


class WaitingCount(unittest.TestCase):
    def count(self, tasks, parked):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "PLAYTEST_QUEUE.md").write_text("\n".join(parked) + "\n", encoding="utf-8")
            with mock.patch.object(appapi, "list_tasks", return_value=tasks):
                return appapi.next_tasks(tmp)["waitingCount"]

    def test_a_task_waits_when_it_needs_you_or_is_parked_for_you(self):
        tasks = [task("T1", "owner"), task("T2", "todo"), task("T3", "todo"), task("T4", "done")]
        self.assertEqual(self.count(tasks, ["T3 - parked: needs your decision"]), 2)

    def test_approving_a_task_takes_it_out_of_the_count_even_while_the_relay_still_lists_it(self):
        tasks = [task("T1", "owner"), task("T2", "todo", approved=True), task("T3", "todo", approved=True), task("T4", "owner", approved=True)]
        parked = ["T2 - parked", "T3 - parked"]
        self.assertEqual(self.count(tasks, parked), 1)      # only T1 still waits for you


if __name__ == "__main__":
    unittest.main()
