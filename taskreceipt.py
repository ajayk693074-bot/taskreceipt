"""Record which checks passed against the current files in a Git worktree."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys


class ReceiptError(Exception):
    """An error the CLI can explain without a traceback."""


def git(*args, cwd=None):
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, check=False
    )
    if result.returncode:
        raise ReceiptError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def git_path(*args, cwd=None):
    return Path(os.fsdecode(git(*args, cwd=cwd).rstrip(b"\r\n")))


def file_marker(path, root):
    # A tracked directory may have been replaced by a link in the checkout.
    for parent in path.parents:
        if parent == root:
            break
        if parent.is_symlink() or parent.is_junction():
            return b"missing"
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return b"missing"
    if stat.S_ISLNK(mode):
        return b"link" + hashlib.sha256(os.fsencode(os.readlink(path))).digest()
    if stat.S_ISREG(mode):
        with path.open("rb") as stream:
            contents = hashlib.file_digest(stream, "sha256").digest()
        return b"file" + bytes([bool(mode & stat.S_IXUSR)]) + contents
    return b"other"


def snapshot(root):
    paths = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", cwd=root)
    digest = hashlib.sha256()
    for name in sorted(set(paths.split(b"\0")) - {b""}):
        marker = file_marker(root / os.fsdecode(name), root)
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(len(marker).to_bytes(8, "big"))
        digest.update(marker)
    return digest.hexdigest()


def init_db(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY,
            goal TEXT NOT NULL,
            checks TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES tasks(id),
            label TEXT NOT NULL,
            command TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            outcome TEXT NOT NULL DEFAULT 'running',
            exit_code INTEGER
        );
    """)


def current_task(db):
    task = db.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 1").fetchone()
    if task is None:
        raise ReceiptError("Start a task with 'start --goal ... --check ...'.")
    return task


def start_task(db, args):
    if not args.goal.strip() or len(args.goal.splitlines()) != 1:
        raise ReceiptError("Use a nonempty, single-line goal.")
    if len(args.check) != len(set(args.check)):
        raise ReceiptError("Each check label must be unique.")
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", c) for c in args.check):
        raise ReceiptError("Check labels must use 1–64 letters, digits, dots, underscores, or hyphens and begin with a letter or digit.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not args.replace and db.execute("SELECT 1 FROM tasks LIMIT 1").fetchone():
            raise ReceiptError("A task already exists. Use 'start --replace' to begin another.")
        db.execute(
            "INSERT INTO tasks (goal, checks) VALUES (?, ?)",
            (args.goal.strip(), json.dumps(args.check)),
        )
    print(f"Started: {args.goal.strip()}")
    return 0


def run_check(db, root, args):
    command = args.command
    if not command:
        raise ReceiptError("Supply a command after the check label.")
    task = current_task(db)
    if args.label not in json.loads(task["checks"]):
        raise ReceiptError(f"Unknown check '{args.label}'. Use 'status' to list required checks.")
    before = snapshot(root)
    with db:
        run = db.execute(
            "INSERT INTO runs (task_id, label, command, fingerprint) VALUES (?, ?, ?, ?)",
            (task["id"], args.label, json.dumps(command), before),
        )
    try:
        exit_code = subprocess.run(command, cwd=root, check=False).returncode
        outcome = "failed" if exit_code else "passed"
        if outcome == "passed" and snapshot(root) != before:
            outcome = "changed"
    except KeyboardInterrupt:
        exit_code, outcome = 130, "interrupted"
    except (OSError, ReceiptError) as error:
        print(f"taskreceipt: {error}", file=sys.stderr)
        exit_code, outcome = 1, "error"
    with db:
        db.execute(
            "UPDATE runs SET outcome = ?, exit_code = ? WHERE id = ?",
            (outcome, exit_code, run.lastrowid),
        )
    print(f"{args.label}: {outcome}")
    if outcome == "changed":
        print("Project files changed during the check. Rerun it to verify the current files.")
    if outcome == "passed":
        return 0
    return exit_code if 0 < exit_code < 256 else 1


def show_status(db, root, require_pass):
    # Read the task and its latest attempts in one database snapshot.
    with db:
        db.execute("BEGIN")
        task = current_task(db)
        runs = db.execute("""
            SELECT * FROM runs
            WHERE id IN (SELECT MAX(id) FROM runs WHERE task_id = ? GROUP BY label)
        """, (task["id"],)).fetchall()
    latest = {run["label"]: run for run in runs}
    fingerprint = snapshot(root) if any(r["outcome"] == "passed" for r in runs) else None
    pending = []
    print(f"Goal: {task['goal']}")
    for label in json.loads(task["checks"]):
        run = latest.get(label)
        state = run["outcome"] if run else "pending"
        if state == "passed" and run["fingerprint"] != fingerprint:
            state = "stale"
        if state != "passed":
            pending.append(label)
        detail = ""
        if run:
            if run["exit_code"] is not None:
                detail += f" (exit {run['exit_code']})"
            detail += f" {run['command']}"
        print(f"- {label}: {state}{detail}")
    if pending:
        print("Checks needing a current pass: " + ", ".join(pending))
    else:
        print("All required checks passed for the current files.")
    return int(require_pass and bool(pending))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("start", help="declare a task and its required checks")
    start.add_argument("--goal", required=True)
    start.add_argument("--check", action="append", required=True, metavar="LABEL")
    start.add_argument("--replace", action="store_true", help="start a new task in this worktree")
    run = sub.add_parser("run", help="execute a required check and record the result")
    run.add_argument("label")
    run.add_argument("command", nargs=argparse.REMAINDER, metavar="COMMAND")
    sub.add_parser("status", help="show the latest results and what needs a rerun")
    sub.add_parser("verify", help="show status and exit 1 if any check needs a current pass")
    args = parser.parse_args(argv)

    try:
        root = git_path("rev-parse", "--show-toplevel")
        database = git_path("rev-parse", "--path-format=absolute", "--git-path",
                            "taskreceipt.sqlite3", cwd=root)
        if args.action != "start" and not database.exists():
            raise ReceiptError("Start a task with 'start --goal ... --check ...'.")
        with closing(sqlite3.connect(database)) as db:
            db.row_factory = sqlite3.Row
            init_db(db)
            if args.action == "start":
                return start_task(db, args)
            if args.action == "run":
                return run_check(db, root, args)
            return show_status(db, root, args.action == "verify")
    except (ReceiptError, OSError, sqlite3.Error) as error:
        print(f"taskreceipt: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
