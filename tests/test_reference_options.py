"""``docs/reference.md`` lists every option of the configuration, with its flag and its default."""

from __future__ import annotations

from pathlib import Path

import pytest

from okto_nexus import config

REFERENCE = (Path(__file__).resolve().parents[1] / "docs" / "reference.md").read_text(encoding="utf-8")
# Every field starts with its environment variable, its flag and its default.
OPTIONS = {
    name: option[:3]
    for fields in (config._INT_FIELDS, config._ENUM_FIELDS, config._BOOL_FIELDS, config._FLOAT_FIELDS)
    for name, option in fields.items()
}

OPTIONS |= {name: (*option[:2], option[2] or "empty") for name, option in config._STRING_FIELDS.items() if name.startswith(("mobile_", "machine_"))}


@pytest.mark.parametrize("name", sorted(OPTIONS))
def test_reference_has_the_option_and_its_default(name: str) -> None:
    variable, flag, default = OPTIONS[name]
    rows = [
        [cell.strip().strip("`") for cell in line.strip("|").split("|")]
        for line in REFERENCE.splitlines()
        if line.startswith("|") and f"`{variable}`" in line
    ]
    assert len(rows) == 1, f"docs/reference.md needs one row for {variable}"
    assert flag in rows[0]
    assert (str(default).lower() if isinstance(default, bool) else str(default)) in rows[0]
