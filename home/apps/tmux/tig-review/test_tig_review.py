import os
import tempfile
import unittest

from tig_review import folder, last_command

WORKTREE = (
    "/home/user/projects/example/.claude/worktrees/feature-with-a-long-descriptive-name"
)


class LastCommandTest(unittest.TestCase):
    def test_reads_a_command_broken_before_status_inside_a_reply(self):
        text = (
            "▌ - Checks, on the staged tree: prettier and eslint on all four files.\n"
            f"▌ - To review: tig -C {WORKTREE}\n"
            "▌   status. All four files are staged and nothing is unstaged.\n"
            "▌ - Message: /tmp/review/commit-1.txt.\n"
        )
        self.assertEqual(last_command(text), [WORKTREE])

    def test_reads_a_command_broken_after_tig(self):
        text = "▌ To review: tig\n▌ -C /repo/worktree status\n"
        self.assertEqual(last_command(text), ["/repo/worktree"])

    def test_reads_a_command_broken_after_the_flag(self):
        text = "│ To review: tig -C │\n│ /repo/worktree status │\n"
        self.assertEqual(last_command(text), ["/repo/worktree"])

    def test_reads_a_path_broken_inside_itself_without_a_space_first(self):
        text = "▌ To review: tig -C /repo/.claude/work\n▌ trees/feature status\n"
        self.assertEqual(
            last_command(text),
            ["/repo/.claude/worktrees/feature", "/repo/.claude/work trees/feature"],
        )

    def test_keeps_a_space_inside_one_line(self):
        text = "tig -C /repo/my worktree status\n"
        self.assertEqual(last_command(text), ["/repo/my worktree"])

    def test_takes_the_last_command(self):
        text = (
            "tig -C /repo/first status\nthen\ntig -C /repo/second status\nmore prose\n"
        )
        self.assertEqual(last_command(text), ["/repo/second"])

    def test_drops_quotes_and_backticks(self):
        text = "> Run `tig -C ../worktree status`.\n"
        self.assertEqual(last_command(text), ["../worktree"])

    def test_finds_nothing_without_status(self):
        self.assertIsNone(last_command("tig -C /repo/worktree\nand nothing else\n"))

    def test_finds_nothing_in_prose_far_from_status(self):
        text = "tig -C is the flag, and the rest of this long sentence never names a path before its status\n"
        self.assertIsNone(last_command(text))

    def test_finds_nothing_without_tig(self):
        self.assertIsNone(last_command("git -C /repo status\n"))


class FolderTest(unittest.TestCase):
    def test_takes_the_first_reading_that_is_a_folder(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "work trees"))
            self.assertEqual(
                folder([f"{root}/worktrees", f"{root}/work trees"], "/"),
                os.path.join(root, "work trees"),
            )

    def test_reads_a_relative_path_from_the_working_directory(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "worktree"))
            os.makedirs(os.path.join(root, "repo"))
            self.assertEqual(
                folder(["../worktree"], os.path.join(root, "repo")),
                os.path.join(root, "worktree"),
            )

    def test_finds_none_when_no_reading_is_a_folder(self):
        self.assertIsNone(folder(["/no/such/folder"], "/"))


if __name__ == "__main__":
    unittest.main()
