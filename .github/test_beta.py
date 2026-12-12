"""Exercise release preparation and the merge gate in a disposable local repository."""

import json
import os
import shutil
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

import beta


class BetaTests(unittest.TestCase):
    def test_release(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as work, chdir(work), patch.dict(os.environ):
            os.environ.update(GITHUB_OUTPUT=str(Path(work, "output")), RUNNER_TEMP=work)

            def git(*args):
                return beta.run(
                    "git",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    *args,
                )

            git("init", "-b", "main")
            for name in ("pyproject.toml", "CITATION.cff"):
                path = Path(name)
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / path, path)
            git("add", ".")
            git("commit", "-m", "Initial")
            before = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", before)
            git("switch", "-c", "develop")
            Path("feature").write_text("new")
            git("add", "feature")
            git("commit", "-m", "feat: add an example")
            git("switch", "-c", "release/beta")
            beta.prepare()
            first = beta.CHANGELOG.read_text()
            beta.prepare()
            self.assertEqual(first, beta.CHANGELOG.read_text())
            self.assertIn("feat: add an example", first)
            tag, version = beta.version_files(beta.FIRST)
            self.assertEqual(beta.next_beta(first), beta.FIRST + 1)
            git("add", "-u")
            git("add", "CHANGELOG.md")
            git("commit", "-m", "chore(release): " + tag)
            head = git("rev-parse", "HEAD")
            tree = git("rev-parse", "HEAD^{tree}")
            git("switch", "main")
            git("merge", "--no-ff", "--no-edit", "release/beta")
            sha = git("rev-parse", "HEAD")
            repo = "owner/test"
            pr = {
                "merged_at": "2026-01-01",
                "merge_commit_sha": sha,
                "base": {"ref": "main"},
                "head": {
                    "ref": "release/beta",
                    "sha": head,
                    "repo": {"full_name": repo},
                },
                "title": "chore(release): " + tag,
            }
            self.assertIsNone(beta.release_pr([], repo, sha))
            self.assertIsNone(beta.release_pr([pr], repo, head))
            self.assertIsNone(beta.release_pr([pr], "fork/test", sha))
            self.assertIsNone(
                beta.release_pr(
                    [pr | {"head": pr["head"] | {"ref": "develop"}}], repo, sha
                )
            )
            self.assertIsNone(beta.release_pr([pr | {"merged_at": None}], repo, sha))
            Path("event").write_text(json.dumps({"before": before}))
            os.environ.update(
                GITHUB_REPOSITORY=repo,
                GITHUB_SHA=sha,
                GITHUB_EVENT_PATH="event",
                GITHUB_REF="refs/heads/main",
                GITHUB_EVENT_NAME="push",
            )
            runner = beta.run

            def mock_gh(*args):
                if args[0] != "gh":
                    return runner(*args)
                return json.dumps([pr]) if args[-1].endswith("/pulls") else tree

            with patch.object(beta, "run", side_effect=mock_gh):
                Path("output").write_text("")
                with patch.dict(os.environ, GITHUB_REF="refs/heads/develop"):
                    beta.gate()
                with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
                    beta.gate()
                self.assertEqual(Path("output").read_text(), "")
                beta.gate()
                self.assertEqual(
                    Path("output").read_text(), f"tag={tag}\nversion={version}\n"
                )
                tree = before
                with self.assertRaises(SystemExit):
                    beta.gate()


if __name__ == "__main__":
    unittest.main()
