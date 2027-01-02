"""The pipeline of a repo, from a sources file (YAML). Steps and sources are config, not code.

  pipeline:
    run_at: "06:30"          # local time of the scheduled run
    weekly_on: mon           # the day of the weekly steps
  steps:                     # what the runner runs, in this order
    - id: bank
      name: Bank and card sync
      run: [uv, run, python, tools/sync.py, fetch]       # or connector: simplefin (see bookbot.connectors)
      schedule: daily        # daily, weekly, monthly or manual
      timeout: 300
      feeds: [bank-home]     # the sources that it refreshes
      windowed: true         # the runner sets the fetch window ("--days N") after an outage
  sources:                   # the data that the books depend on, with its age
    - id: bank-home
      name: Banks and cards
      book: home
      files: ["home/sync/*.beancount"]
      schedule: daily        # daily, weekly, monthly, manual or closed
      stale_days: 10
      how: "bookbot pipeline.run"

A step can name a connector in place of a command. The runner then runs `python -m bookbot.connectors.run` for it,
and `options` holds the settings of the connector (each connector checks them):

    - id: bank
      connector: simplefin
      secret: keychain:bookbot-simplefin       # the access URL. Never the value.
      windowed: true
      writes: ["home/sync/simplefin/*.beancount"]
      options: {out: "home/sync/simplefin/{year}.beancount", accounts: {"ACT-1": {account: "Assets:Bank:Checking"}}}

A connector step with no `window.days` asks for the days of its connector (`window_days`; SimpleFIN: 14), not 30.

A step is a unit of work. A source is a unit of data. A step can feed several sources, and a source can have no
step (a person or an agent refreshes it: `how` says how).

A step whose data is gathered outside the pipeline (an agent that reads a mailbox, a person) says who in `fed_by`.
It is never due: a run does not run it, and the plan says "fed by <who>". It runs only when asked by name (`only`).
The sources that it feeds still go old after their `stale_days`:

    - id: mail
      run: [uv, run, python, tools/mail.py, record]
      fed_by: "the mail agent"
      feeds: [mail-home]
"""

import fnmatch
import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, model_validator

from bookbot.config import ConfigError

StepSchedule = Literal["daily", "weekly", "monthly", "manual"]
SourceSchedule = Literal["daily", "weekly", "monthly", "manual", "closed"]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SOURCES_NAME = "sources.yaml"
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def _normalize_repo_path(field_name: str, item: str) -> str:
    raw = item.replace("\\", "/")
    p = PurePosixPath(raw)
    if not raw or p.is_absolute() or Path(item).is_absolute() or _DRIVE_PREFIX.match(raw) or ".." in p.parts:
        raise ValueError(f"{field_name}: {item!r} must be a relative path inside the repo (no '..')")
    norm = p.as_posix()
    if norm in ("", "."):
        raise ValueError(f"{field_name}: {item!r} must be a relative path inside the repo (not '.')")
    return norm


class Window(BaseModel):
    """The fetch window in days, the margin after an outage, and the most days to ask for."""

    model_config = ConfigDict(extra="forbid")
    days: int = 30
    margin: int = 7
    catch_up_max: int = 90


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str = ""
    run: list[str] = Field(default_factory=list)  # A command. Its last output line is the JSON step report.
    connector: str = ""  # A connector: a name (entry point bookbot.connectors) or "package.module:Class". One of run and connector.
    options: dict[str, Any] = Field(default_factory=dict)  # The settings of the connector. Its Options model checks them.
    schedule: StepSchedule = "daily"
    timeout: int = 300
    needs: list[str] = Field(default_factory=list)  # Steps that run first.
    feeds: list[str] = Field(default_factory=list)  # The sources that it refreshes.
    writes: list[str] = Field(default_factory=list)  # Globs from the repo root: the only files that it may change.
    windowed: bool = False
    window: Window = Field(default_factory=Window)
    secret: str = ""  # A reference (keychain:NAME, keychain:SERVICE/ACCOUNT, env:NAME or file:PATH). Never the value.
    profile: Literal["auto-post", "staged", ""] = ""
    triggers: list[str] = Field(default_factory=list)  # The triggers that may run it (for example the local ones). Empty: all.
    # Who gathers the data of the step outside the pipeline (an agent, a person). Set: the step is never due, and a
    # run does not run it; it runs only when asked by name. Its sources still go old after their stale_days.
    fed_by: str = ""

    def runs_on(self, trigger: str | None) -> bool:
        """True when a run with this trigger may run the step. No trigger, or no list: yes."""
        return not trigger or not self.triggers or trigger in self.triggers

    @model_validator(mode="after")
    def _one_way_to_run(self, info: ValidationInfo):
        if bool(self.run) == bool(self.connector):
            raise ValueError(f"step {self.id}: give `run` or `connector` (one of them)")
        if self.secret:
            from bookbot.connectors.secrets import SecretError, check_ref

            try:
                check_ref(self.secret)
            except SecretError as e:
                raise ValueError(f"step {self.id}: `secret`: {e}") from None
        if self.options and not self.connector:
            raise ValueError(f"step {self.id}: `options` is for a connector step only")
        if self.connector:
            from bookbot.connectors import ConnectorError, check_options, load_connector
            root = (info.context or {}).get("root")  # load_pipeline gives it: the repo of sources.yaml.
            try:
                check_options(self.connector, self.options, root)
                default_days = getattr(load_connector(self.connector, root), "window_days", 0)
            except ConnectorError as e:
                raise ValueError(f"step {self.id}: {e}") from None
            if default_days and "days" not in self.window.model_fields_set:  # The connector knows its overlap.
                self.window = Window(**{**self.window.model_dump(exclude_unset=True), "days": default_days})
        return self


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str = ""
    book: str
    entity: str = ""
    files: list[str] = Field(default_factory=list)  # Globs from the repo root: the ledger files that hold its data.
    input: dict | None = None  # A hand-kept input file: {file, key}. Its date is the date of the source.
    schedule: SourceSchedule = "manual"
    stale_days: int | None = None  # None: the data is never old.
    how: str = ""  # How to refresh it.


class Command(BaseModel):
    """A check that is a command. Exit code 0 means that it passed."""

    model_config = ConfigDict(extra="forbid")
    id: str
    run: list[str]
    timeout: int = 600


class PipelineSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_at: str = "06:30"
    weekly_on: Weekday = "mon"
    # The command of a scheduled run. "{trigger}" becomes who started it.
    command: list[str] = Field(default_factory=lambda: ["uv", "run", "bookbot", "pipeline.execute", "--no-dry-run",
                                                        "--commit", "--trigger", "{trigger}"])
    # Who runs the steps. "bookbot": bookbot.pipeline.runner (pipeline.execute). "external": the command above is
    # the repo's own runner, and pipeline.execute refuses a real run.
    engine: Literal["bookbot", "external"] = "bookbot"
    preflight: list[Command] = Field(default_factory=list)  # Code tests, before a step runs. A failure stops the run.
    checks: list[Command] = Field(default_factory=list)  # Data checks after the steps, besides check.all.
    pre_commit: list[str] = Field(default_factory=list)  # A command on the staged files (a secret scan). Not 0: no commit.
    push: bool = False  # Push after the commit.
    keep_runs: int = 60  # Runs that stay in the log.
    retry_wait: int = 15  # Seconds before the one retry of a failed step (not after a timeout).
    writes: list[str] = Field(default_factory=list)  # Globs that the runner itself, or a person between runs, may change.
    log: str = ""  # The run log (a ledger file of ingest-run and ingest-step entries), from the repo root.
    log_dir: str = ""  # Optional folder for one YYYYMMDD-HHMMSS-<trigger>.beancount file per run.
    log_copies: list[str] = Field(default_factory=list)  # Extra log files or folders to mirror each run into.
    commit_failed_log: bool = False  # Commit only the run log when checks or preflight fail.
    preflight_grace_days: int = Field(default=0, ge=0)  # Days to tolerate consecutive preflight failures.
    pre_pull: bool = False  # Run conflict-free git pull --rebase --autostash before planning steps.
    derived_files: list[str] = Field(default_factory=list)  # Globs/paths auto-resolved during sync_main().
    state_dir: str = ".ingest"  # The live status (status.json) and the run lock. Not in git.
    # audit.commits: signature statuses of git (%G?) that count as a commit of a person, besides G. E: the key is
    # not on this machine. U: a good signature of a key with no trust. Empty: both are audited. See pipeline/audit.py.
    audit_trust: list[Literal["E", "U"]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _time(self):
        hour, _, minute = self.run_at.partition(":")
        if not (hour.isdigit() and minute.isdigit() and int(hour) < 24 and int(minute) < 60):
            raise ValueError(f"run_at is HH:MM, not {self.run_at!r}")
        if self.log_dir:
            self.log_dir = _normalize_repo_path("log_dir", self.log_dir)
        self.log_copies = [_normalize_repo_path("log_copies", item) for item in self.log_copies]
        if not self.log_dir:
            folder_copies = [c for c in self.log_copies if not c.endswith(".beancount")]
            if folder_copies:
                raise ValueError(
                    f"log_copies: folder entries ({', '.join(folder_copies)}) require pipeline.log_dir to be set "
                    "(or end with '.beancount' for a single-file log copy)"
                )
        self.derived_files = [_normalize_repo_path("derived_files", item) for item in self.derived_files]
        return self

    def argv(self, trigger: str = "cli") -> list[str]:
        """The command of a run. "{trigger}" in an argument becomes who started the run (cli, button, mcp, api)."""
        return [a.replace("{trigger}", trigger) for a in self.command]

    @property
    def hour(self) -> int:
        return int(self.run_at.split(":")[0])

    @property
    def minute(self) -> int:
        return int(self.run_at.split(":")[1])


def _twice(ids: list[str]) -> list[str]:
    return sorted({i for i in ids if ids.count(i) > 1})


class Pipeline(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pipeline: PipelineSettings = Field(default_factory=PipelineSettings)
    steps: list[Step] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ids_and_links(self):
        step_ids, source_ids = [s.id for s in self.steps], [s.id for s in self.sources]
        if _twice(step_ids):
            raise ValueError(f"step ids used two times: {', '.join(_twice(step_ids))}")
        if _twice(source_ids):
            raise ValueError(f"source ids used two times: {', '.join(_twice(source_ids))}")
        for s in self.steps:
            unknown = [n for n in s.needs if n not in step_ids]
            if unknown:
                raise ValueError(f"step {s.id}: needs unknown steps: {', '.join(unknown)}")
            unknown = [n for n in s.feeds if n not in source_ids]
            if unknown:
                raise ValueError(f"step {s.id}: feeds unknown sources: {', '.join(unknown)}")
        self.ordered()  # Refuse a cycle at load.
        return self

    def step(self, step_id: str) -> Step:
        for s in self.steps:
            if s.id == step_id:
                return s
        raise KeyError(f"no step {step_id!r}")

    def source(self, source_id: str) -> Source:
        for s in self.sources:
            if s.id == source_id:
                return s
        raise KeyError(f"no source {source_id!r}")

    def ordered(self) -> list[Step]:
        """The steps in run order: each step after the steps that it needs. The file order breaks ties."""
        done: list[str] = []
        left = list(self.steps)
        while left:
            ready = [s for s in left if all(n in done for n in s.needs)]
            if not ready:
                raise ValueError(f"steps need each other in a circle: {', '.join(s.id for s in left)}")
            done.append(ready[0].id)
            left.remove(ready[0])
        return [self.step(i) for i in done]

    def allowlist(self) -> list[str]:
        """Every glob that a run may change and commit: the `writes` of the pipeline and of each step. The files of
        a source are not in it: a source can show a file that only a person may change (an approved year file)."""
        return sorted(set(self.pipeline.writes) | {g for s in self.steps for g in s.writes})

    def allowed(self, path: str) -> bool:
        return any(fnmatch.fnmatchcase(path, pattern) for pattern in self.allowlist())


def load_pipeline(path: Path | str) -> Pipeline:
    """The pipeline of a sources file. Raise ConfigError (a ValueError) that names the file and each problem, as
    books.yaml does: the command line prints it as one JSON line. A connector of a step is looked up for the repo of
    the file (its books.yaml plugins)."""
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: not valid YAML: {' '.join(str(e).split())}") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: the file must be a mapping (pipeline, steps, sources)")
    try:
        return Pipeline.model_validate(raw, context={"root": path.resolve().parent})
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'top level'}: {err['msg']}" for err in e.errors())
        raise ConfigError(f"{path}: {problems}") from None
