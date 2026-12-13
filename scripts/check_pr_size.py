#!/usr/bin/env python3
"""Stop a pull request from carrying more than 17 changed files.

Small pull requests are reviewed properly; huge ones are skimmed. The limit is 17 files per PR/branch.

Modes (pick one):
  --staged           files staged for the commit being made (pre-commit hook): the whole branch is checked
                     as "already on the branch + staged now"
  --base REF         files changed on this branch compared with REF (default origin/main): pre-push hook and CI
Exit code 1 and a message listing the files when the count is over the limit."""
import argparse
import subprocess
import sys

MAX_FILES = 17


def git(*args):
    result = subprocess.run(["git", *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(args)} failed")
    return [line for line in result.stdout.splitlines() if line.strip()]


def branch_files(base):
    """Files that differ between the merge-base with ``base`` and HEAD."""
    return set(git("diff", "--name-only", f"{base}...HEAD"))


def staged_files():
    return set(git("diff", "--cached", "--name-only"))


def check(files, limit=MAX_FILES):
    """Returns an error message, or None when the count is fine."""
    if len(files) <= limit:
        return None
    listing = "\n".join(f"  - {name}" for name in sorted(files))
    return (f"ERROR: this change touches {len(files)} files, but a pull request may contain at most {limit}.\n"
            f"Split the work into smaller branches/PRs ({len(files) - limit} file(s) too many).\n{listing}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--staged", action="store_true")
    group.add_argument("--base", default=None)
    parser.add_argument("--limit", type=int, default=MAX_FILES)
    args = parser.parse_args(argv)
    try:
        if args.staged:
            base = "origin/main"
            try:
                files = branch_files(base) | staged_files()
            except RuntimeError:        # no origin/main yet (fresh clone, first commit)
                files = staged_files()
        else:
            files = branch_files(args.base or "origin/main")
    except RuntimeError as exc:
        print(f"check_pr_size: could not count files ({exc}); not blocking.", file=sys.stderr)
        return 0
    message = check(files, args.limit)
    if message:
        print(message, file=sys.stderr)
        return 1
    print(f"PR size OK: {len(files)} of {args.limit} files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
