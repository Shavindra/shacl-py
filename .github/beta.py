"""Prepare an independent beta PR and authenticate its merge before publishing."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

BASE = "0.4.1"
FIRST = 16
CHANGELOG = Path("CHANGELOG.md")
BRANCH = "release/beta"


def run(*args):
    return subprocess.check_output(args, text=True, encoding="utf-8").strip()


def output(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        print(f"{name}={value}", file=stream)


def next_beta(changelog):
    previous = re.findall(
        rf"^## v{re.escape(BASE)}-beta\.(\d+)$", changelog, re.MULTILINE
    )
    return max([FIRST - 1, *map(int, previous)]) + 1


def history(ref):
    if not run("git", "ls-tree", "--name-only", ref, "--", str(CHANGELOG)):
        return "# Changelog"
    return run("git", "show", f"{ref}:{CHANGELOG}")


def version_files(beta, write=False):
    tag = f"v{BASE}-beta.{beta}"
    version = f"{BASE}b{beta}"
    patterns = [
        ("pyproject.toml", r'^(version = ")[^"]+(")$', 1),
        ("CITATION.cff", r"^(version: )\S+()$", 1),
    ]
    for name, pattern, count in patterns:
        path = Path(name)
        contents = path.read_text(encoding="utf-8")
        updated, hits = re.subn(
            pattern,
            lambda m: m[1] + version + m[2],
            contents,
            count=count,
            flags=re.MULTILINE,
        )
        if hits != count or (not write and updated != contents):
            raise SystemExit(f"{path} does not match {tag}")
        if write:
            path.write_text(updated, encoding="utf-8")
    return tag, version


def prepare():
    # The last accepted changelog on main is the only counter. Refreshes of
    # the same open PR must keep its number, even if develop moves.
    base = "origin/main"
    before = history(base)
    commits = run("git", "log", "--no-merges", "--format=%s", f"{base}..HEAD")
    notes = [
        line
        for line in commits.splitlines()
        if re.match(
            r"^(feat|fix|perf|refactor|build|ci|docs|test|chore|revert|style)(\([^)]+\))?!?: .+",
            line,
        )
        and not line.startswith(("chore(release):", "chore(sync):"))
    ]
    if not notes or not run(
        "git", "diff", "--name-only", base, "HEAD", "--", ".", ":(exclude)CHANGELOG.md"
    ):
        print("No changes to release.")
        return
    tag, version = version_files(next_beta(before), write=True)
    body = "\n".join(f"- {line}" for line in notes)
    CHANGELOG.write_text(
        f"# Changelog\n\n## {tag}\n\n{body}\n\n"
        + before.removeprefix("# Changelog").strip()
        + "\n",
        encoding="utf-8",
    )
    Path(os.environ["RUNNER_TEMP"], "notes.md").write_text(
        body + "\n", encoding="utf-8"
    )
    output("tag", tag)
    output("version", version)


def release_pr(prs, repo, sha):
    return next(
        (
            pr
            for pr in prs
            if pr["merged_at"]
            and pr["merge_commit_sha"] == sha
            and pr["base"]["ref"] == "main"
            and pr["head"]["ref"] == BRANCH
            and (pr["head"]["repo"] or {}).get("full_name") == repo
        ),
        None,
    )


def gate():
    if (
        os.environ.get("GITHUB_EVENT_NAME") != "push"
        or os.environ.get("GITHUB_REF") != "refs/heads/main"
    ):
        return
    repo, sha = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    if run("git", "rev-parse", "HEAD") != sha:
        raise SystemExit("Unexpected checkout")
    prs = json.loads(run("gh", "api", f"repos/{repo}/commits/{sha}/pulls"))
    pr = release_pr(prs, repo, sha)
    if not pr:
        print("This push did not merge a release PR.")
        return
    previous = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["before"]
    tag, version = version_files(next_beta(history(previous)))
    if pr["title"] != f"chore(release): {tag}":
        raise SystemExit("Unexpected release title or beta counter")
    # Squash and merge commits are both valid if their source trees match.
    head = run(
        "gh",
        "api",
        f"repos/{repo}/git/commits/{pr['head']['sha']}",
        "--jq",
        ".tree.sha",
    )
    if run("git", "rev-parse", "HEAD^{tree}") != head:
        raise SystemExit("Release tree differs from the reviewed PR")
    sections = CHANGELOG.read_text(encoding="utf-8").split("\n## ")
    if len(sections) < 2 or not sections[1].startswith(tag + "\n"):
        raise SystemExit("Missing release notes")
    Path("release-notes.md").write_text(
        sections[1].split("\n", 1)[1].strip() + "\n", encoding="utf-8"
    )
    output("tag", tag)
    output("version", version)


if __name__ == "__main__":
    {"prepare": prepare, "gate": gate}[sys.argv[1]]()
