"""Named tasks: the common commands of a repo, from the `tasks:` list of books.yaml.

  task.list   the tasks with their help (read).
  task.run    run one task from the repo root. It returns the exit code, the seconds and the last lines of output.

A task that does not write (`writes: false`) also runs as a dry run, because it changes nothing. A task that writes
runs only with dry_run false. A dry run of it shows the command and runs nothing. On the api and ui surfaces a real run
needs the word RUN. Do not make a task for a command that fetches, sends, books or moves money: those keep their own
guarded paths.
"""

import subprocess
import time

from pydantic import BaseModel, Field

from bookbot.config import Task, load_books
from bookbot.ops import OpError, op

TAIL_LINES = 20
TAIL_WIDTH = 200  # Characters in a line of the tail.
CONFIRM = "RUN"


class TaskRow(BaseModel):
    id: str
    help: str
    writes: bool
    run: list[str]


class ListIn(BaseModel):
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class ListOut(BaseModel):
    ok: bool = True
    tasks: list[TaskRow]


class RunIn(BaseModel):
    name: str = Field(description="the id of the task (see task.list)")
    dry_run: bool = Field(True, description="a task that writes runs only when this is false. A task that does not "
                                            "write runs in both cases.")
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class RunOut(BaseModel):
    ok: bool
    ran: bool  # False: a dry run of a task that writes. Nothing ran.
    dry_run: bool
    command: list[str]
    exit_code: int | None = None
    seconds: float = 0.0
    tail: list[str] = Field(default_factory=list)


@op("task.list", ListIn, ListOut, ui="Tasks")
def task_list(inp: ListIn) -> ListOut:
    """List the named tasks of this repo (the common commands) with their help text."""
    return ListOut(tasks=[TaskRow(id=t.id, help=t.help, writes=t.writes, run=t.run) for t in load_books(inp.root).tasks])


def _tail(text: str) -> list[str]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return [ln[:TAIL_WIDTH] for ln in lines[-TAIL_LINES:]]


def _find(tasks: list[Task], name: str) -> Task:
    for t in tasks:
        if t.id == name:
            return t
    raise OpError(f"no task {name!r}. Tasks: {', '.join(t.id for t in tasks) or 'none'}")


@op("task.run", RunIn, RunOut, writes=True, confirm=CONFIRM, ui="Run task")
def task_run(inp: RunIn) -> RunOut:
    """Run one named task from the repo root. A task that writes needs dry_run false; a dry run shows its command."""
    books = load_books(inp.root)
    task = _find(books.tasks, inp.name)
    if task.writes and inp.dry_run:
        return RunOut(ok=True, ran=False, dry_run=True, command=task.run)
    start = time.monotonic()
    try:
        done = subprocess.run(task.run, cwd=books.root, check=False, capture_output=True, text=True,
                              timeout=task.timeout, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode(errors="replace")
        return RunOut(ok=False, ran=True, dry_run=inp.dry_run, command=task.run, exit_code=None,
                      seconds=round(time.monotonic() - start, 1), tail=_tail(out) + [f"timeout after {task.timeout} s"])
    except OSError as exc:
        return RunOut(ok=False, ran=True, dry_run=inp.dry_run, command=task.run, exit_code=None,
                      seconds=round(time.monotonic() - start, 1), tail=[f"cannot run: {exc}"[:TAIL_WIDTH]])
    return RunOut(ok=done.returncode == 0, ran=True, dry_run=inp.dry_run, command=task.run, exit_code=done.returncode,
                  seconds=round(time.monotonic() - start, 1), tail=_tail(done.stdout + "\n" + done.stderr))
