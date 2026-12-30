"""What an agent can have now: the computers, their harnesses with models, and the project folders.

The page shows these choices one by one. An agent that creates agents and the
Administrator read all of them here, at the moment when they need them.
"""

from __future__ import annotations

import asyncio
from typing import Any

from nexus_connector_core.console.harness import HARNESS_LABELS, PERMISSION_MODES

from ..errors import ErrorCode, OktoNexusError

#: Pi can offer some hundreds. With one harness in the question, all of them come.
MAX_MODELS = 40
_PATIENCE = 30.0


def _model(offered: dict[str, Any], usual: list[str]) -> dict[str, Any]:
    levels = offered["thinking"]
    return {name: offered[name] for name in ("id", "name", "description", "group") if offered.get(name) and (
        name != "name" or offered["name"] != offered["id"])} | ({} if levels == usual else {"thinking": levels})


async def _offer(machine, harness: str, version: str | None, *, every_model: bool) -> dict[str, Any]:
    said = {"harness": harness, "label": HARNESS_LABELS[harness], "version": version,
            "permission_modes": list(PERMISSION_MODES[harness])}
    try:
        async with asyncio.timeout(_PATIENCE):
            found = await machine.models(harness)
    except (OktoNexusError, TimeoutError):
        return said | {"models": None, "note": "It did not list its models. Leave the model out to use its default."}
    usual, models = found["default_thinking"], found["models"]
    shown = models if every_model else models[:MAX_MODELS]
    return said | {"thinking": usual, "models": [_model(item, usual) for item in shown]} | (
        {"more_models": len(models) - len(shown)} if len(shown) < len(models) else {})


async def _computer(machine_id: str | None, machine, folders: list[dict[str, Any]], harness: str | None) -> dict[str, Any]:
    said = {"computer_id": machine_id, "name": machine.name, "online": machine_id is None or machine.online, "folders": folders}
    try:
        installed = await machine.harnesses() if said["online"] else {}
    except OktoNexusError:
        installed, said["online"] = {}, False
    wanted = [name for name in HARNESS_LABELS if installed.get(name, {}).get("available") and harness in (None, name)]
    return said | {"harnesses": await asyncio.gather(*(
        _offer(machine, name, installed[name].get("version"), every_model=harness is not None) for name in wanted))}


async def agent_options(machines, folders: dict[str | None, list[dict[str, Any]]], *, harness: str | None = None,
                        only: frozenset[str | None] | None = None) -> list[dict[str, Any]]:
    """``folders``: the projects of each computer. ``only``: leave out the other computers. A computer that
    the person removed does not appear. A model without ``thinking`` has the levels of its harness."""
    if harness is not None and harness not in HARNESS_LABELS:
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "That harness is not supported.", {"supported": sorted(HARNESS_LABELS)})
    known = {None: machines.get(None)} | machines.all()
    return await asyncio.gather(*(_computer(key, machine, folders.get(key, []), harness) for key, machine in known.items()
                                  if only is None or key in only))


def refuse_unknown(harness: str, offered: dict[str, Any], *, model: str | None, thinking: str | None, chosen: bool = True) -> None:
    """A model that the harness does not have would fail only later, at the first message.
    ``chosen=False``: the model was there before, and the person can have typed a name that is not in the list."""
    label, models = HARNESS_LABELS[harness], {item["id"]: item for item in offered["models"]}
    if model and model not in models:
        if not chosen:
            return
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, f"{label} does not list the model {model!r} there. Choose one of these, or "
                             "leave it out. Only the person can enter another name, in the form of the agent.",
                             {"models": list(models)[:MAX_MODELS]})
    levels = models[model].get("thinking", offered["default_thinking"]) if model else offered["default_thinking"]
    if thinking and thinking not in levels:
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, f"{model or 'The default model'} of {label} does not have the thinking level "
                             f"{thinking!r}.", {"thinking": levels})
