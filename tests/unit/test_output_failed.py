"""SURFACE-15: when printing a result fails after its run has ended, the user gets the code, the
run_id and the next step (E015), not a traceback."""

import pytest
import typer

from fin.audit import codes
from fin.services import result
from fin.services.result import Done, show


def test_a_result_that_cannot_be_printed_ends_with_e015_and_the_run_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    echo = typer.echo

    def narrow_terminal(message: str = "", err: bool = False) -> None:
        if not err:
            raise UnicodeEncodeError("charmap", message, 0, 1, "character maps to <undefined>")
        echo(message, err=err)

    monkeypatch.setattr(result.typer, "echo", narrow_terminal)

    with pytest.raises(typer.Exit) as ended:
        show(Done(["engagement opened"], "r-42"))

    assert ended.value.exit_code == 2
    err = capsys.readouterr().err
    assert err.startswith("E015: run r-42 ended, but its result could not be printed")
    assert "\nrun r-42\n" in err
    assert f"next: {codes.next_step('E015')}" in err
