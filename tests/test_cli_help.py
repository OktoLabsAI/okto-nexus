"""The help names every option, and --version shows the version."""
from importlib.metadata import version

import pytest

from okto_nexus import config
from okto_nexus.adapters.inbound.cli.main import main


@pytest.mark.parametrize("option", ["--version", "-V"])
def test_version(option, capsys):
    assert main([option]) == 0
    assert capsys.readouterr().out == f"okto-nexus {version('okto-nexus')}\n"


def test_the_help_of_serve_names_every_setting_once(capsys):
    assert main(["serve", "--help"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("  --")]
    shown = [line.split()[0] for line in lines]
    settings = [definition[1] for fields in (config._PATH_FIELDS, config._BOOL_FIELDS, config._ENUM_FIELDS,
                config._FLOAT_FIELDS, config._INT_FIELDS, config._STRING_FIELDS) for definition in fields.values()]
    assert {name: shown.count(name) for name in settings} == dict.fromkeys(settings, 1)
    assert "  --mobile-server-address TEXT (default empty)" in lines and not [line for line in lines if "(default )" in line]


@pytest.mark.parametrize("command", ["service", "connect", "work", "session", "doctor", "preset", "tail",
                                     "admin prune", "admin issue-keys", "admin export"])
def test_a_command_says_that_it_takes_the_options_of_serve(command, capsys):
    with pytest.raises(SystemExit) as end:
        main([*command.split(), "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert end.value.code == 0 and "`okto-nexus serve" in text and "--home" in text
