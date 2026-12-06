"""Plan page: after a finished plan there is one clearly named main action (add its tasks to the project), the other buttons are marked optional, and the
confirmation says where the tasks go and that nothing is built yet."""
import pathlib
import unittest

JS = (pathlib.Path(__file__).resolve().parent.parent / "dashboard" / "council.js").read_text(encoding="utf-8")


class NextStep(unittest.TestCase):
    def test_one_main_button_says_what_it_does(self):
        self.assertEqual(JS.count('id="pl-tasks"'), 1)
        self.assertIn("Add the plan's tasks to the project", JS)
        self.assertIn("Next step: put this plan's tasks into your project", JS)

    def test_the_vague_old_label_is_gone(self):
        self.assertNotIn(">Add to Tasks<", JS)
        self.assertNotIn("Use Add to Tasks", JS)

    def test_the_other_buttons_are_optional_and_say_what_they_do(self):
        for text in ("Optional:", "Ask the AIs for one more round", "Save the plan text as PLAN-REVIEW.md", "Copy the plan text"):
            self.assertIn(text, JS)
        self.assertIn("it does not add tasks", JS)

    def test_after_adding_it_says_what_to_do_next(self):
        self.assertIn("The tasks from this plan are in your project", JS)
        self.assertIn("press <b>Start relay</b>", JS)

    def test_the_confirmation_names_the_project_and_says_nothing_is_built_yet(self):
        self.assertIn("tasks to ${target}?", JS)
        self.assertIn("Nothing is built yet", JS)


if __name__ == "__main__":
    unittest.main()
