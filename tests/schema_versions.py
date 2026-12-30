"""The migrations of this version, for tests that upgrade an old database."""

from okto_nexus.adapters.outbound.sqlite.migrations import _default_migrations_dir


def versions_after(version: int) -> list[int]:
    """Every later migration, so that a new one does not change an old test."""
    return sorted(number for path in _default_migrations_dir().glob("*.sql")
                  if (number := int(path.name.split("_")[0])) > version)


def kept(before: dict[str, list[tuple]], after: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
    """The old tables of ``after`` with their old columns. A migration adds a column at the end."""
    return {name: sorted((row[:len(rows[0])] for row in after[name]), key=repr) if rows else after[name]
            for name, rows in before.items()}
