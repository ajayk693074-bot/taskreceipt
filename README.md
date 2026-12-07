# TaskReceipt

TaskReceipt is a local verification tracker for AI-assisted coding. Declare the checks a task needs, run them through TaskReceipt, and leave a receipt that the next session can read.

When the project files change after a check passes, the receipt marks that result **stale**. This helps catch a common mistake in long coding tasks: citing a test run from before the final edit.

## Quick start

Requires Git and Python 3.12 or newer. Clone this repository or save `taskreceipt.py` somewhere you can call it. The CLI uses the Python standard library.

From the Git worktree where you are making changes, run the following commands with the path to your copy of the script. This example uses a project's Python test suite.

```sh
python /path/to/taskreceipt.py start --goal "Fix CSV export" --check tests
python /path/to/taskreceipt.py run tests -- python -m unittest discover
python /path/to/taskreceipt.py verify
```

Example receipt after a later edit:

```text
Goal: Fix CSV export
- tests: stale (exit 0) ["python", "-m", "unittest", "discover"]
Checks needing a current pass: tests
```

- Use one `--check LABEL` for each required check when you start the task.
- Run as many attempts as you need with `run LABEL -- COMMAND [ARGS ...]`. Commands run from the worktree root with their usual terminal output.
- Use `status` to resume a task or make a handoff. It exits successfully when it prints a receipt, regardless of check results.
- Use `verify` as a final gate. It exits with `0` when every required check has a current pass, `1` when any check needs a current pass, and `2` on a usage or setup error.
- Add `--replace` to `start` to begin a new task in the same worktree.

## Using it with a coding assistant

Add this instruction to your project guidance and give the assistant the script path:

> Start a TaskReceipt for the requested change with the checks needed to verify it. Run those checks through TaskReceipt. Before reporting completion, run `verify` and include any checks that still need a current pass. When resuming the same task, read `status` first.

## What a receipt covers

A receipt records the command arguments, exit code, and a fingerprint of tracked and unignored files in the current worktree. TaskReceipt checks those files before and after a successful command. Ignored build output, nested repository contents, environment variables, installed tools, external services, and Git index state are outside the fingerprint. A command that intentionally writes project files may need a separate read-only verification command.

Receipts live in a SQLite database in the worktree's Git metadata directory. They stay local to that worktree, including when you commit changes or use linked worktrees. Command output streams to your terminal and is not stored. Use environment variables for secrets so they stay out of the recorded command arguments.

## Run the repository tests

```sh
python -m unittest discover -v
```
