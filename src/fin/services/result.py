"""What a service returns, and the audited run every service works in.

`Done` and `Refused` share `ok`, `lines`, `code` and `run_id`, so the UI renders either one; the
CLI echoes the lines and exits with `Refused.exit_code` (`show`)."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

import typer

from fin.audit.errors import EXIT_COMMAND_ERROR, EXIT_OK, FinError, OutputFailed, UnexpectedError
from fin.audit.logger import Run, is_defect, json_mode
from fin.db.conn import batch
from fin.wording import ended_with_failures


@dataclass(frozen=True)
class Done:
    lines: list[str]
    run_id: str
    ok: ClassVar[bool] = True
    code: ClassVar[None] = None
    partial: ClassVar[bool] = False


@dataclass(frozen=True)
class Refused:
    """A refusal with its error code; `run_id` is None when it was refused before a run started.
    `code` is None only when the run did its work but recorded failures (some files loaded, some
    not): `done` holds what was done, and the result is `partial`, not refused."""

    code: str | None
    message: str
    run_id: str | None = None
    exit_code: int = EXIT_COMMAND_ERROR
    done: tuple[str, ...] = ()
    next: str | None = None
    context: dict[str, Any] = field(default_factory=dict)
    ok: ClassVar[bool] = False

    @property
    def lines(self) -> list[str]:
        return [*self.done, self.message]

    @property
    def partial(self) -> bool:
        return self.code is None

    @classmethod
    def before_run(cls, error: FinError) -> "Refused":
        step = error.what_to_do()
        context = dict(error.context or {})
        return cls(error.code, error.message, None, error.exit_code, next=step, context=context)


ActionResult = Done | Refused
Progress = Callable[[str], None]


def perform(
    root: Path, command: str, args: dict[str, Any], body: Callable[[Run], list[str]]
) -> ActionResult:
    """Run `body` as an audited run of `command`, like `fin.audit.logger.execute` but returning the
    result instead of exiting. A FinError, or a defect (E012, `is_defect`), is printed to stderr
    with the run_id and its next step, logged with its code and returned as a Refused with both;
    an interrupt is raised again."""
    run = Run(command, args, root)
    run.as_json = False
    lines: list[str] = []
    refused: FinError | None = None
    exit_code = EXIT_OK
    try:
        run.start(required=True)
        with batch():
            lines = body(run)
        exit_code = run.exit_code
    except FinError as exc:
        run.log_error(command, exc.message, exc.code, exc.context)
        refused, exit_code = exc, exc.exit_code
    except BaseException as exc:
        run.log_unexpected(command, exc)
        if not is_defect(exc):
            run.finish(EXIT_COMMAND_ERROR)
            raise
        refused = UnexpectedError(run.unexpected_message(exc))
        exit_code = EXIT_COMMAND_ERROR
    step = None if refused is None else refused.what_to_do(**run.values())
    if refused is not None:
        run.failure(refused.code, refused.message, refused.context, step)
    exit_code = run.finish(exit_code)
    if refused is not None:
        context = dict(refused.context or {})
        code, message = refused.code, refused.message
        return Refused(code, message, run.run_id, exit_code, next=step, context=context)
    if exit_code != EXIT_OK:
        message = ended_with_failures(run.run_id, exit_code)
        return Refused(None, message, run.run_id, exit_code, tuple(lines))
    return Done(lines, run.run_id)


def show(result: ActionResult, as_json: bool = False) -> None:
    """The CLI's rendering: the lines on stdout (a refusal's message, run_id and next step are on
    stderr already, `perform`), then the exit code of a refusal. With FIN_OUTPUT=json, one object
    instead, as with `as_json`. When printing fails after the run has ended (E015), the code, the
    run_id and the next step go to stderr."""
    try:
        if as_json or json_mode({}):
            typer.echo(json.dumps(as_data(result), default=str))
        else:
            for line in result.done if isinstance(result, Refused) else result.lines:
                typer.echo(line)
    except (OSError, UnicodeError) as exc:
        failed = OutputFailed(
            f"run {result.run_id} ended, but its result could not be printed: {exc}"
        )
        typer.echo(f"{failed}\nrun {result.run_id}\nnext: {failed.what_to_do()}", err=True)
        raise typer.Exit(failed.exit_code) from exc
    if isinstance(result, Refused):
        raise typer.Exit(result.exit_code)


def as_data(result: ActionResult) -> dict[str, Any]:
    """A result as one JSON object: ok, lines and run_id; a refusal is the failure object of JSON
    mode (error, message, context, run_id, next), with `lines` for what was done before it."""
    if isinstance(result, Refused):
        data: dict[str, Any] = {"error": result.code, "message": result.message}
        data |= {"context": result.context, "run_id": result.run_id, "next": result.next}
        return data | ({"lines": list(result.done)} if result.done else {})
    return {"ok": True, "lines": result.lines, "run_id": result.run_id}
