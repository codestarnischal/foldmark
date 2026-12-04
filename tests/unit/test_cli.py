import pytest

from axiom.cli import main


def test_cli_requires_a_command():
    with pytest.raises(SystemExit):
        main([])


def test_cli_has_no_order_submission_commands(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out.lower()
    for forbidden in ("order", "submit", "broker", "trade"):
        assert forbidden not in out.split("{")[1].split("}")[0]
