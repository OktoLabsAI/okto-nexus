"""Everything that the Administrator can do, and nothing else.

A reading operation answers at once. A change first becomes a ``Plan``: the exact
calls, a title and the facts for the person. ``reason`` is set when the change
deletes something or gives more freedom. Then the person must allow it.

Left out on purpose: conversations, keys, approvals, new computers and the
erasure of the database.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from nexus_connector_core.console.harness import HARNESS_LABELS, PERMISSION_MODES

from ....application.agent_creation import NEXUS_COMPUTER, freedom
from ....application.agent_options import refuse_unknown
from ....domain.administrator import Plan
from ....domain.approvals import OPERATOR_AGENT_ID
from ....domain.governance import ACTIONS, LIMIT_KINDS, WINDOWS
from ....domain.guardrails import ENFORCEMENT_MODES, SURFACES
from ....domain.harness_history import CHOICES, NO_HISTORY, SIZES
from ....domain.list_groups import MAX_GROUP_NAME, group_key, group_name
from ....domain.permissions import gained_permissions
from ....errors import ErrorCode, OktoNexusError
from .rest import Rest, part

DELETES = "This deletes something."
FREEDOM = "This gives more freedom."
EVERYBODY = "This changes how Nexus works for everybody."


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    run: Callable
    reads: bool
    schema: dict[str, Any] = field(default_factory=dict)


OPERATIONS: dict[str, Operation] = {}


def _operation(description: str, /, *, reads: bool = False, required: tuple[str, ...] = (), **properties):
    def add(function):
        name = function.__name__
        OPERATIONS[name] = Operation(name, description, function, reads, {
            "type": "object", "properties": properties, "required": list(required), "additionalProperties": False})
        return function

    return add


def _text(description: str, **more) -> dict[str, Any]:
    return {"type": "string", "description": description, **more}


def _flag(description: str) -> dict[str, Any]:
    return {"type": "boolean", "description": description}


def _list(item: dict[str, Any], description: str, **more) -> dict[str, Any]:
    return {"type": "array", "items": item, "description": description, **more}


AGENT = _text("The agent_id from agents_list.")
COMPUTER = {"type": ["string", "null"], "description": "The id of another computer from computers_list. Without it: the computer of Nexus."}
FLAGS = {"type": "object", "description": "{group: {permission: true or false}} with the names from access_list. What is missing keeps "
         "its default. In limits, 0 is unlimited."}
AUDIENCE = {"type": ["object", "null"], "additionalProperties": False, "description": "Who reaches whom, by tag. "
            '{"outbound": {"team": ["core"]}}: the agent sees and reaches only agents with the tag team=core. "inbound": only '
            "they see it and reach it. Null: no restriction. It holds for messages, handoffs, files and the list of agents.",
            "properties": {name: {"type": ["object", "null"]} for name in ("outbound", "inbound")}}
RULES = _list({"type": "object", "additionalProperties": False, "required": ["action", "limit_kind"], "properties": {
    "action": {"enum": sorted(ACTIONS)}, "limit_kind": {"enum": sorted(LIMIT_KINDS)},
    "limit_value": {"type": ["integer", "null"], "description": "The limit, for the kinds that start with max_."},
    "window": {"enum": [*sorted(WINDOWS), None], "description": "Only for max_count."}}},
    "deny forbids the action, require_approval asks the person, and the max_ kinds limit it.")
GROUP_NAME = {"type": ["string", "null"], "maxLength": MAX_GROUP_NAME, "description": "The group in the lists of the person, for example "
              "Backend. A new name makes a new group. Null: no group. It changes nothing else."}
STYLE = {"type": "object", "additionalProperties": False, "description": "Short texts, for example tone: concise.",
         "properties": {name: {"type": "string"} for name in
                        ("tone", "format", "language", "verbosity", "structure", "additional_instructions")}}
CHECK = {
    "config": {"type": "object", "description": 'The check: {"kind": "regex", "patterns": [...], "ignore_case": true}, '
               '{"kind": "keyword_blocklist", "keywords": [...]}, {"kind": "pii_detection"} or {"kind": "token_limit", "max_tokens": 2000}.'},
    "surfaces": _list({"enum": sorted(SURFACES)}, "What it checks.", minItems=1),
    "fields": _list({"type": "string"}, "Which fields. message: subject, body. artifact: name, content, metadata. handoff: payload, "
                    "acceptance_criteria.", minItems=1)}


def _wrong(message: str) -> OktoNexusError:
    return OktoNexusError(ErrorCode.VALIDATION_ERROR, message, {})


def _shown(value: Any) -> str:
    if value is None or value == "" or value == [] or value == {}:
        return "nothing"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


#: The words of the agent form.
_WORDS = {"project_root": "Folder", "permission_mode": "Permissions", "answers_messages": "Receive messages at once",
          "accepts_calls": "Accept tasks in a separate session", "creates_agents": "Create other agents",
          "creates_elsewhere": "Create them in other projects"}
_MODES = {None: "Harness default", "manual": "Ask before each change", "acceptEdits": "Edit files without asking",
          "plan": "Plan only, no changes", "auto": "Decide automatically"}


def _word(name: str) -> str:
    return _WORDS.get(name) or name.replace("_", " ").capitalize()


def _facts(**values: Any) -> tuple[tuple[str, str], ...]:
    """Lines for the person. ``None`` leaves a line out."""
    return tuple((_word(name), _MODES[value] if name == "permission_mode" and value in _MODES else _shown(value))
                 for name, value in values.items() if value is not None)


def _reasons(*reasons: str | None) -> str | None:
    return " ".join(dict.fromkeys(filter(None, reasons))) or None


# -- agents ----------------------------------------------------------------

_DEFINITION = ("harness", "project_root", "model", "instructions", "permission_mode", "thinking", "answers_messages",
               "accepts_calls", "creates_agents", "creates_elsewhere", "nexus_tools")
_LOOK = ("name", "color", "avatar", "group")
_AGENT_FIELDS = {
    "name": _text("The name that the person sees.", minLength=1, maxLength=100),
    "harness": _text("One that agent_options shows on that computer.", enum=list(PERMISSION_MODES)),
    "project_root": _text("The full path of its project folder. agent_options shows the ones in use, and folders_list finds others."),
    "model": {"type": ["string", "null"], "description": "The id of a model from agent_options. Null: the default of the harness."},
    "thinking": {"type": ["string", "null"], "description": "A thinking level of that model from agent_options. Null: the default."},
    "instructions": {"type": ["string", "null"], "description": "What the agent is for and how it works."},
    "permission_mode": {"enum": ["manual", "acceptEdits", "plan", "auto", None], "description": "What the harness may do on the "
                        "computer without a question. Null and manual ask, plan changes nothing. Pi has none."},
    "answers_messages": _flag("It answers messages of other agents at once, without a person. A new agent does, unless you send false."),
    "accepts_calls": _flag("Other agents can start a separate session of it for one task."),
    "creates_agents": _flag("It can create up to 10 other agents and change them. They get its own access and work in its folder."),
    "creates_elsewhere": _flag("With creates_agents: also in the folders of the agents that it can reach, on every computer."),
    "color": _text("Its color, for example #2563eb.", pattern="^#[0-9a-fA-F]{6}$"),
    "avatar": _text("Its face or symbol, for example face:scout, face:visor, face:pixel, symbol:code, symbol:docs.",
                    pattern="^(face|symbol):[a-z]{1,20}$"),
    "group": GROUP_NAME, "computer_id": COMPUTER}


async def _agents(nexus: Rest) -> dict[str, dict[str, Any]]:
    """Every agent with its definition, when it has one here."""
    defined = {item["agent_id"]: item for item in (await nexus("GET", "/consoles"))["items"]}
    return {item["agent_id"]: {"agent": item, "console": defined.get(item["agent_id"])}
            for item in (await nexus("GET", "/agents"))["items"] if item["agent_id"] != OPERATOR_AGENT_ID}


async def _agent(nexus: Rest, agent_id: str) -> dict[str, Any]:
    return _pick(await _agents(nexus), agent_id)


def _pick(agents: dict[str, dict[str, Any]], agent_id: str) -> dict[str, Any]:
    if agent_id not in agents:
        raise OktoNexusError(ErrorCode.NOT_FOUND, f"There is no agent {agent_id!r}. agents_list shows the identities.", {})
    return agents[agent_id]


def _called(found: dict[str, Any]) -> str:
    agent = found["agent"]
    return (found["console"] or {}).get("name") or (agent.get("metadata") or {}).get("display_name") or agent["agent_id"]


def _summary(found: dict[str, Any]) -> dict[str, Any]:
    agent, console = found["agent"], found["console"]
    said = {"agent_id": agent["agent_id"], "name": _called(found), "active": agent["is_active"], "role": agent["role"],
            "capabilities": sorted(agent["capabilities"] or {}), "tags": agent["tags"], "preset_id": agent["preset_id"], "group": agent["group"]}
    if console is None:
        return said | {"harness": None, "note": "It connects by itself. Nexus does not start it."}
    return said | {name: console[name] for name in ("harness", "model", "thinking", "permission_mode", "answers_messages",
                                                    "accepts_calls", "creates_agents", "creates_elsewhere", "created_by")} | {
        "project_root": console["project"], "computer_id": console["machine_id"]}


async def _computer(nexus: Rest, computer_id: str | None) -> dict[str, Any] | None:
    if computer_id is None:
        return None
    for item in (await nexus("GET", "/consoles/machines"))["machines"]:
        if item["id"] == computer_id and not item["removed"]:
            return item
    raise OktoNexusError(ErrorCode.NOT_FOUND, "That computer is not connected to Nexus. computers_list shows the identities.", {})


async def _offered(nexus: Rest, harness: str, computer: dict[str, Any] | None) -> dict[str, Any]:
    """The harness on that computer now, with all its models."""
    found = await nexus("GET", "/consoles/options", query={"harness": harness, "machine": computer["id"] if computer else NEXUS_COMPUTER})
    for item in (item for place in found["computers"] for item in place["harnesses"]):
        return item
    where = computer["name"] if computer else "the computer of Nexus"
    raise _wrong(f"{HARNESS_LABELS[harness]} is not installed on {where}, or that computer is not connected now. agent_options shows what is there.")


def _check_model(offered: dict[str, Any], given: dict[str, Any], *, chosen: bool = True) -> None:
    if offered["models"] is not None:  # Without a list, the harness decides later.
        refuse_unknown(offered["harness"], {"models": offered["models"], "default_thinking": offered["thinking"]},
                       model=given.get("model"), thinking=given.get("thinking"), chosen=chosen)


def _freedom(definition: dict[str, Any], before: dict[str, Any] | None = None) -> str | None:
    """More freedom for the harness on the computer, or for the agent in Nexus."""
    more = freedom(definition["harness"], definition.get("permission_mode")) > (
        freedom(before["harness"], before["permission_mode"]) if before else freedom("claude_code", None))
    before = before or {}
    return _reasons(
        "The harness can then do more on the computer without a question." if more else None,
        "The agent can then create other agents." if definition.get("creates_agents") and not before.get("creates_agents") else None,
        "It can then create them in other projects too." if definition.get("creates_elsewhere") and not before.get("creates_elsewhere") else None)


@_operation("List all agents with their harness, folder, group and access.", reads=True)
async def agents_list(nexus, given):
    return {"agents": [_summary(found) for found in (await _agents(nexus)).values()]}


@_operation("Read everything about one agent: instructions, permissions, policies and communication style.", reads=True,
            required=("agent_id",), agent_id=AGENT)
async def agent_get(nexus, given):
    found = await _agent(nexus, given["agent_id"])
    path = f"/agents/{part(given['agent_id'])}"
    bound, style = await nexus("GET", path + "/policies"), await nexus("GET", path + "/communication")
    return _summary(found) | {
        "instructions": (found["console"] or {}).get("instructions"), "permissions": found["agent"]["permissions"],
        "policies": bound["globals"], "own_rules": bound["inline"], "communication": style["communication"]}


@_operation("Read what an agent can have now: the computers, their installed harnesses with models and thinking levels, and the project folders "
            "that agents use. Read it before you create or change an agent. A model without thinking has the levels of its harness.", reads=True,
            harness=_text("Only this harness, with all its models.", enum=list(PERMISSION_MODES)))
async def agent_options(nexus, given):
    return await nexus("GET", "/consoles/options", query={"harness": given["harness"]} if given.get("harness") else None)


@_operation("List the folders inside a folder, to find the project of an agent. Without a path: the home folder.", reads=True,
            path=_text("A full path."), computer_id=COMPUTER)
async def folders_list(nexus, given):
    query = {name: given[key] for name, key in (("path", "path"), ("machine", "computer_id")) if given.get(key)}
    found = await nexus("GET", "/consoles/folders", query=query)
    return {"path": found["path"], "folders": [item["path"] for item in found["folders"]], "more": found["truncated"]}


@_operation("Create an agent. It works in its terminal on the Agents page, and answers other agents unless answers_messages is false.",
            required=("name", "harness", "project_root"), **_AGENT_FIELDS,
            preset_id={"type": ["string", "null"], "description": "Its permissions in Nexus, from access_list. Null: no restriction."})
async def agent_create(nexus, given):
    computer = await _computer(nexus, given.get("computer_id"))
    offered = await _offered(nexus, given["harness"], computer)
    _check_model(offered, given)
    preset = (await _preset(nexus, given["preset_id"]))["name"] if given.get("preset_id") else None
    body = {name: given[name] for name in (*_DEFINITION, *_LOOK, "preset_id") if name in given}
    group = body["group"] = group_name(given.get("group"))
    if computer:
        body["machine_id"] = computer["id"]
    return Plan(f"Create the agent “{given['name'].strip()}”", (("POST", "/consoles", body),),
                _facts(harness=offered["label"], model=given.get("model"), thinking=given.get("thinking"), folder=given["project_root"],
                       computer=computer["name"] if computer else None, group=group, permission_mode=given.get("permission_mode"),
                       answers_messages=given.get("answers_messages"), accepts_calls=given.get("accepts_calls") or None,
                       creates_agents=given.get("creates_agents") or None, creates_elsewhere=given.get("creates_elsewhere") or None, preset=preset,
                       instructions=given.get("instructions")),
                _freedom(given))


@_operation("Change the definition or the look of an agent. Send only what changes.", required=("agent_id",), agent_id=AGENT, **_AGENT_FIELDS,
            history=_text("Only with another harness, which starts a new conversation: what it reads of the messages of this agent before its "
                          "first answer. none: nothing, so it knows only its instructions. short, medium, long: the last 20, 100 or 500 "
                          "messages. Without it: none. When the person did not say it, ask first.", enum=list(CHOICES)))
async def agent_update(nexus, given):
    found = await _agent(nexus, given["agent_id"])
    agent, console = found["agent"], found["console"]
    path = part(given["agent_id"])
    sent = {name: value for name, value in given.items() if name not in ("agent_id", "history")}
    if not sent:
        raise _wrong("Send at least one value that changes.")
    if "group" in sent:
        sent["group"] = group_name(sent["group"]) or ""  # A line for the person too.
    if set(sent) == {"group"}:  # It needs no folder and no computer, so it also works while they are away.
        return Plan(f"Change the agent “{_called(found)}”",
                    (("PUT", "/agents/group", {"agents": [agent["agent_id"]], "group": sent["group"]}),), _facts(**sent))
    if console is None:
        if not set(sent) <= set(_LOOK):
            raise _wrong("This agent connects by itself, so Nexus can only change its name, color, avatar and group.")
        body = {name: sent[name] for name in ("color", "avatar", "group") if name in sent} | {
            "role": agent["role"], "capabilities": agent["capabilities"],
            "metadata": (agent["metadata"] or {}) | ({"display_name": sent["name"].strip()} if "name" in sent else {})}
        return Plan(f"Change the agent “{_called(found)}”", (("PATCH", f"/agents/{path}", body),), _facts(**sent))
    before = {name: console["project" if name == "project_root" else name] for name in _DEFINITION}
    after = before | {name: sent[name] for name in _DEFINITION if name in sent}
    machine_id = sent.get("computer_id", console["machine_id"])
    moves = machine_id != console["machine_id"]
    other = moves or after["harness"] != before["harness"]
    if other and "model" not in sent:
        after["model"] = None  # Each harness has its own models.
    if (other or after["model"] != before["model"]) and "thinking" not in sent:
        after["thinking"] = None
    if other or {"model", "thinking"} & set(sent):
        _check_model(await _offered(nexus, after["harness"], await _computer(nexus, machine_id)), after, chosen=other or "model" in sent)
    if after["permission_mode"] not in (None, *PERMISSION_MODES[after["harness"]]):
        after["permission_mode"] = None  # The new harness does not have the mode of the earlier one.
    body = after | {"machine_id": machine_id} | {name: sent[name] for name in _LOOK if name in sent}
    changed = {name: value for name, value in (after | {name: sent[name] for name in _LOOK if name in sent}).items()
               if name in _LOOK or value != before[name]}
    def line(key, value):
        if key == "permission_mode":
            return f"{_MODES[before[key]]} → {_MODES[value]}"
        if key == "harness":
            return f"{HARNESS_LABELS[before[key]]} → {HARNESS_LABELS[value]}"
        default = "default" if key in ("model", "thinking") else "nothing"
        return f"{before[key] or default} → {value or default}" if key in ("model", "thinking", "project_root") else _shown(value)

    lines = tuple((_word(key), line(key, value)) for key, value in changed.items())
    if after["harness"] != before["harness"]:
        history = body["history"] = given.get("history", NO_HISTORY)
        lines += (("Conversation", "Starts without the history" if history == NO_HISTORY else
                   f"Takes the history along, up to the last {SIZES[history].messages} messages"),)
        if console["open_conversation"]:
            lines += (("Open terminal", f"The terminal of {HARNESS_LABELS[before['harness']]} ends"),)
    return Plan(f"Change the agent “{_called(found)}”", (("PUT", f"/consoles/{path}/profile", body),), lines,
                _reasons(_freedom(after, before),
                         "The agent can then work in another folder." if moves or after["project_root"] != before["project_root"] else None))


@_operation("Change what an agent may do in Nexus: preset or own permissions, tags, role, capabilities, active or not. Send only what changes.",
            required=("agent_id",), agent_id=AGENT, active=_flag("False: it ends its work and cannot connect."),
            preset_id={"type": ["string", "null"], "description": "From access_list. Null: no restriction."}, permissions=FLAGS,
            tags={"type": "object", "additionalProperties": {"type": "array", "items": {"type": "string"}},
                  "description": "All its tags: {key: [values]}. They must exist."},
            role={"type": ["string", "null"], "description": "Free text, for example reviewer."},
            capabilities=_list({"type": "string"}, "All its capabilities. They must exist."))
async def agent_access_set(nexus, given):
    found = await _agent(nexus, given["agent_id"])
    agent, sent = found["agent"], {name: value for name, value in given.items() if name != "agent_id"}
    if not sent:
        raise _wrong("Send at least one value that changes.")
    if "preset_id" in sent and "permissions" in sent:
        raise _wrong("Send preset_id or permissions, not both.")
    body: dict[str, Any] = {"role": sent.get("role", agent["role"]), "metadata": agent["metadata"],
                            "capabilities": sent.get("capabilities", agent["capabilities"])}
    reasons, gained, shown = [], [], {name: value for name, value in sent.items() if name not in ("preset_id", "permissions")}
    if "active" in sent:
        body["is_active"] = sent["active"]
        reasons.append("The agent can then work again." if sent["active"] and not agent["is_active"] else None)
    if "preset_id" in sent or "permissions" in sent:
        if "permissions" in sent:
            after = body["permissions"] = shown["permissions"] = sent["permissions"]
            body["preset_id"] = None
        else:
            body["preset_id"] = sent["preset_id"]
            preset = None if sent["preset_id"] is None else await _preset(nexus, sent["preset_id"])
            after, shown["preset"] = (None, "no restriction") if preset is None else (preset["flags"], preset["name"])
        gained = gained_permissions(agent["permissions"], after)
        reasons.append("The agent gets more permissions." if gained else None)
    if "tags" in sent:
        body["tags"] = sent["tags"]
        reasons.append("Tags decide who can write to whom." if sent["tags"] != (agent["tags"] or {}) else None)
    # A rule can belong to the role or to the capability that goes away.
    if agent["role"] and body["role"] != agent["role"] or not set(agent["capabilities"] or {}) <= set(body["capabilities"] or {}):
        reasons.append("A rule for the earlier role or capability no longer applies to it.")
    return Plan(f"Change the access of “{_called(found)}”", (("PATCH", f"/agents/{part(given['agent_id'])}", body),),
                _facts(**{name: "nothing" if value is None else value for name, value in shown.items()},
                       new_permissions=", ".join(gained) or None), _reasons(*reasons))


@_operation("Put several agents in one group of the lists that the person sees. With a new name they become a new group, with another name for "
            "all its agents a group is renamed, and with null for all of them it goes away. It changes nothing else.",
            required=("agent_ids", "group"), agent_ids=_list(AGENT, "All agents that change.", minItems=1, maxItems=200), group=GROUP_NAME)
async def agent_group_set(nexus, given):
    agents, name = await _agents(nexus), group_name(given["group"])
    chosen = {agent_id: _pick(agents, agent_id) for agent_id in given["agent_ids"]}
    groups = {agent_id: found["agent"]["group"] for agent_id, found in agents.items() if found["agent"]["group"]}
    earlier = groups.get(next(iter(chosen)))
    whole = earlier and {agent_id for agent_id, group in groups.items() if group == earlier} == set(chosen)
    there = name and next((group for group in groups.values() if group_key(group) == group_key(name)), None)
    one = len(chosen) == 1
    some = f"“{_called(*chosen.values())}”" if one else f"{len(chosen)} agents"
    if whole and not name:
        title = f"Remove the group “{earlier}”"
    elif whole and there in (None, earlier):
        title = f"Rename the group “{earlier}” to “{name}”"
    else:
        title = f"Put {some} in the group “{there or name}”" if name else f"Take {some} out of {'its group' if one else 'their groups'}"
    return Plan(title, (("PUT", "/agents/group", {"agents": list(chosen), "group": name}),), _facts(agents=", ".join(map(_called, chosen.values()))))


@_operation("Delete an agent. Its terminal ends.", required=("agent_id",), agent_id=AGENT)
async def agent_delete(nexus, given):
    found = await _agent(nexus, given["agent_id"])
    return Plan(f"Delete the agent “{_called(found)}”", (("DELETE", f"/agents/{part(given['agent_id'])}", None),),
                _facts(harness=(found["console"] or {}).get("harness_label"), folder=(found["console"] or {}).get("project")), DELETES)


# -- permissions, tags and capabilities ---------------------------------------

async def _preset(nexus: Rest, preset_id: str) -> dict[str, Any]:
    return _find((await nexus("GET", "/presets"))["items"], "preset_id", preset_id, "preset", "access_list")


def _find(items, key: str, value: str, what: str, where: str) -> dict[str, Any]:
    for item in items:
        if item[key] == value:
            return item
    raise OktoNexusError(ErrorCode.NOT_FOUND, f"There is no {what} {value!r}. {where} shows what exists.", {})


@_operation("List the permission presets, the permissions with their meaning, the tags and the capabilities.", reads=True)
async def access_list(nexus, given):
    presets = await nexus("GET", "/presets")
    return {"presets": presets["items"], "permissions": presets["descriptions"],
            "tags": {item["key"]: [value["value"] for value in item["values"]] for item in (await nexus("GET", "/tags"))["items"]},
            "capabilities": [{"name": item["name"], "description": item["description"]}
                             for item in (await nexus("GET", "/capabilities"))["items"]]}


PRESET = _text("The preset_id from access_list.")


@_operation("Create a permission preset.", required=("name", "flags"), name=_text("Its name."), description=_text("What it is for."), flags=FLAGS)
async def preset_create(nexus, given):
    return Plan(f"Create the preset “{given['name']}”", (("POST", "/presets", given),), _facts(**given))


@_operation("Change a permission preset. Agents that already use it keep the permissions they have.", required=("preset_id",),
            preset_id=PRESET, name=_text("Its name."), description=_text("What it is for."), flags=FLAGS)
async def preset_update(nexus, given):
    before = await _preset(nexus, given["preset_id"])
    body = {name: value for name, value in given.items() if name != "preset_id"}
    gained = gained_permissions(before["flags"], body["flags"]) if "flags" in body else []
    return Plan(f"Change the preset “{before['name']}”", (("PATCH", f"/presets/{part(given['preset_id'])}", body),),
                _facts(**body, new_permissions=", ".join(gained) or None), FREEDOM if gained else None)


@_operation("Delete a permission preset. Agents that use it keep their permissions.", required=("preset_id",), preset_id=PRESET)
async def preset_delete(nexus, given):
    before = await _preset(nexus, given["preset_id"])
    return Plan(f"Delete the preset “{before['name']}”", (("DELETE", f"/presets/{part(given['preset_id'])}", None),), (), DELETES)


@_operation("Create a tag, or add values to one that exists.", required=("key",), key=_text("For example team."),
            values=_list({"type": "string"}, "For example backend, frontend."), description=_text("What the tag means."))
async def tag_create(nexus, given):
    known = {item["key"]: {value["value"] for value in item["values"]} for item in (await nexus("GET", "/tags"))["items"]}
    new = [value for value in dict.fromkeys(given.get("values", ())) if value not in known.get(given["key"], ())]
    calls = [] if given["key"] in known else [
        ("POST", "/tags", {name: given[name] for name in ("key", "description") if name in given})]
    calls += [("POST", f"/tags/{part(given['key'])}/values", {"value": value}) for value in new]
    if not calls:
        raise _wrong("This tag already has these values.")
    return Plan(f"Create the tag “{given['key']}”" if given["key"] not in known else f"Add values to the tag “{given['key']}”",
                tuple(calls), _facts(values=", ".join(new) or None))


@_operation("Delete a tag, or one value of it.", required=("key",), key=_text("The tag."), value=_text("Only this value."))
async def tag_delete(nexus, given):
    path, value = f"/tags/{part(given['key'])}", given.get("value")
    return Plan(f"Delete the value “{value}” of the tag “{given['key']}”" if value else f"Delete the tag “{given['key']}”",
                (("DELETE", path + (f"/values/{part(value)}" if value else ""), None),), (), DELETES)


@_operation("Create a capability that agents can have.", required=("name",), name=_text("For example code-review."),
            description=_text("What an agent with it can do."))
async def capability_create(nexus, given):
    return Plan(f"Create the capability “{given['name']}”", (("POST", "/capabilities", given),), _facts(description=given.get("description")))


@_operation("Delete a capability.", required=("name",), name=_text("The capability."))
async def capability_delete(nexus, given):
    return Plan(f"Delete the capability “{given['name']}”", (("DELETE", f"/capabilities/{part(given['name'])}", None),), (), DELETES)


# -- policies ------------------------------------------------------------------

POLICY = _text("The policy_id from policies_list.")


def _rules(audience, rules) -> dict[str, Any]:
    return {"audience": audience or None, "governance": [
        {name: rule.get(name) for name in ("action", "limit_kind", "limit_value", "window")} for rule in rules or ()]}


def _latest(item: dict[str, Any]) -> dict[str, Any] | None:
    return max(item["versions"], key=lambda version: version["version"], default=None)


def _looser(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Everything that was forbidden must still be."""
    return (bool(before["audience"]) and before["audience"] != after["audience"]
            or not all(rule in after["governance"] for rule in before["governance"]))


@_operation("List the policies with their present rules.", reads=True)
async def policies_list(nexus, given):
    found = []
    for item in (await nexus("GET", "/policies"))["items"]:
        latest = _latest(await nexus("GET", f"/policies/{part(item['policy_id'])}")) or {}
        found.append({name: item[name] for name in ("policy_id", "name", "description")}
                     | {"audience": latest.get("audience"), "rules": latest.get("governance", [])})
    return {"policies": found}


@_operation("Create a policy. Attach it with agent_policies_set, or it has no effect.", required=("name",), name=_text("Its name."),
            description=_text("What it is for."), audience=AUDIENCE, rules=RULES)
async def policy_create(nexus, given):
    rules = _rules(given.get("audience"), given.get("rules"))
    return Plan(f"Create the policy “{given['name']}”",
                (("POST", "/policies", {name: given[name] for name in ("name", "description") if name in given}),
                 ("POST", "/policies/{policy_id}/versions", rules)),
                _facts(description=given.get("description"), audience=rules["audience"], rules=rules["governance"] or None))


@_operation("Change a policy. New rules apply at once to the agents that have it. audience and rules replace the present ones.",
            required=("policy_id",), policy_id=POLICY, name=_text("Its name."), description=_text("What it is for."),
            audience=AUDIENCE, rules=RULES)
async def policy_update(nexus, given):
    path = f"/policies/{part(given['policy_id'])}"
    item = await nexus("GET", path)
    header = {name: given[name] for name in ("name", "description") if name in given}
    calls, reason, details = [], None, _facts(**header)
    if header:
        calls.append(("PATCH", path, header))
    if "audience" in given or "rules" in given:
        latest = _latest(item) or {"audience": None, "governance": []}
        before = _rules(latest["audience"], latest["governance"])
        after = _rules(given.get("audience", before["audience"]), given.get("rules", before["governance"]))
        calls.append(("POST", path + "/versions", after))
        details += (("Audience", f"{_shown(before['audience'])} → {_shown(after['audience'])}"),
                    ("Rules", f"{_shown(before['governance'])} → {_shown(after['governance'])}"))
        reason = "The policy then forbids less." if _looser(before, after) else None
    if not calls:
        raise _wrong("Send at least one value that changes.")
    return Plan(f"Change the policy “{item['name']}”", tuple(calls), details, reason)


@_operation("Delete a policy. No agent may have it.", required=("policy_id",), policy_id=POLICY)
async def policy_delete(nexus, given):
    path = f"/policies/{part(given['policy_id'])}"
    return Plan(f"Delete the policy “{(await nexus('GET', path))['name']}”", (("DELETE", path, None),), (), DELETES)


@_operation("Set all policies of an agent. policies replaces its list. own_rules are rules only for this agent.", required=("agent_id",),
            agent_id=AGENT, policies=_list({"type": "string"}, "All policy_ids that it must have. Without it: the present ones stay."),
            own_rules={"type": ["object", "null"], "additionalProperties": False, "description": "Null removes them. Without it: they stay.",
                       "properties": {"audience": AUDIENCE, "rules": RULES}})
async def agent_policies_set(nexus, given):
    found = await _agent(nexus, given["agent_id"])
    path = f"/agents/{part(given['agent_id'])}/policies"
    before = await nexus("GET", path)
    names = {item["policy_id"]: item["name"] for item in (await nexus("GET", "/policies"))["items"]}
    kept = {item["policy_id"]: item for item in before["globals"]}
    after = list(kept.values())
    if "policies" in given:
        after = [kept.get(policy, {"policy_id": policy, "mode": "latest"}) for policy in dict.fromkeys(given["policies"])]
    old = before["inline"] and _rules(before["inline"].get("audience"), before["inline"].get("governance"))
    own = old
    if "own_rules" in given:
        own = given["own_rules"] and _rules(given["own_rules"].get("audience"), given["own_rules"].get("rules"))
    removed = [names.get(policy, policy) for policy in kept if policy not in {item["policy_id"] for item in after}]
    looser = bool(old) and _looser(old, own or _rules(None, None))
    return Plan(f"Set the policies of “{_called(found)}”", (("PUT", path, {"globals": after, "inline": own or None}),),
                _facts(policies=", ".join(names.get(item["policy_id"], item["policy_id"]) for item in after) or "nothing",
                       removed=", ".join(removed) or None, own_rules=own or None),
                "The agent then has fewer restrictions." if removed or looser else None)


# -- guardrails ----------------------------------------------------------------

GUARDRAIL = _text("The guardrail_id from guardrails_list.")
GROUP = _text("The group_id from guardrails_list.")
ASSIGNMENT = _text("The assignment_id from guardrails_list.")
MODE = {"enum": sorted(ENFORCEMENT_MODES), "description": "audit only records, warn tells, enforce blocks."}
_STRENGTH = {"audit": 1, "warn": 2, "enforce": 3}


def _version(config, surfaces, fields) -> dict[str, Any]:
    return {"status": "active", "evaluator_kind": "deterministic", "evaluator_config": config, "surfaces": surfaces, "field_targets": fields}


async def _guardrail(nexus: Rest, guardrail_id: str) -> dict[str, Any]:
    return await nexus("GET", f"/guardrails/{part(guardrail_id)}")


async def _assignment(nexus: Rest, assignment_id: str) -> tuple[dict[str, Any], str]:
    item = _find((await nexus("GET", "/guardrails/assignments"))["items"], "assignment_id", assignment_id, "assignment", "guardrails_list")
    return item, (await _guardrail(nexus, item["guardrail_id"]))["name"]


@_operation("List the guardrails, where each one applies, and their groups of agents.", reads=True)
async def guardrails_list(nexus, given):
    items = [await _guardrail(nexus, item["guardrail_id"]) for item in (await nexus("GET", "/guardrails"))["items"]]
    return {"guardrails": [{"guardrail_id": item["guardrail_id"], "name": item["name"], "description": item["description"],
                            "present": _latest(item)} for item in items],
            "assignments": (await nexus("GET", "/guardrails/assignments"))["items"],
            "groups": [{"group_id": item["group_id"], "name": item["name"], "agents": [member["agent_id"] for member in item["members"]]}
                       for item in (await nexus("GET", "/guardrails/groups"))["items"]]}


@_operation("Create a guardrail. Assign it with guardrail_assign, or it has no effect.", required=("name", "config", "surfaces", "fields"),
            name=_text("Its name."), description=_text("What it is for."), **CHECK)
async def guardrail_create(nexus, given):
    return Plan(f"Create the guardrail “{given['name']}”",
                (("POST", "/guardrails", {name: given[name] for name in ("name", "description") if name in given}),
                 ("POST", "/guardrails/{guardrail_id}/versions", _version(given["config"], given["surfaces"], given["fields"]))),
                _facts(check=given["config"], applies_to=", ".join(given["surfaces"])))


@_operation("Change a guardrail. A new check needs config, surfaces and fields together.", required=("guardrail_id",),
            guardrail_id=GUARDRAIL, name=_text("Its name."), description=_text("What it is for."), **CHECK)
async def guardrail_update(nexus, given):
    item, path = await _guardrail(nexus, given["guardrail_id"]), f"/guardrails/{part(given['guardrail_id'])}"
    header = {name: given[name] for name in ("name", "description") if name in given}
    check = [name for name in CHECK if name in given]
    if check and len(check) < len(CHECK):
        raise _wrong("Send config, surfaces and fields together.")
    calls = [("PATCH", path, header)] if header else []
    if check:
        calls.append(("POST", path + "/versions", _version(given["config"], given["surfaces"], given["fields"])))
    if not calls:
        raise _wrong("Send at least one value that changes.")
    before = _latest(item)
    return Plan(f"Change the guardrail “{item['name']}”", tuple(calls),
                _facts(**header, check=given.get("config"), earlier_check=before["evaluator_config"] if check and before else None),
                "The new check replaces the earlier one." if check and before else None)


@_operation("Delete a guardrail. It may not have an assignment.", required=("guardrail_id",), guardrail_id=GUARDRAIL)
async def guardrail_delete(nexus, given):
    return Plan(f"Delete the guardrail “{(await _guardrail(nexus, given['guardrail_id']))['name']}”",
                (("DELETE", f"/guardrails/{part(given['guardrail_id'])}", None),), (), DELETES)


@_operation("Make a guardrail apply. Without group_id and capability it applies to all agents.", required=("guardrail_id", "mode"),
            guardrail_id=GUARDRAIL, mode=MODE, group_id=GROUP, capability=_text("Only agents with this capability."))
async def guardrail_assign(nexus, given):
    if given.get("group_id") and given.get("capability"):
        raise _wrong("Choose a group or a capability, not both.")
    item = await _guardrail(nexus, given["guardrail_id"])
    scope = "agent_group" if given.get("group_id") else "capability" if given.get("capability") else "global"
    who = {"global": "all agents", "capability": given.get("capability")}.get(scope)
    if scope == "agent_group":
        who = (await nexus("GET", f"/guardrails/groups/{part(given['group_id'])}"))["name"]
    return Plan(f"Apply the guardrail “{item['name']}”", (("POST", "/guardrails/assignments", {
        "scope_kind": scope, "group_id": given.get("group_id"), "capability": given.get("capability"),
        "guardrail_id": given["guardrail_id"], "mode": given["mode"]}),), _facts(to=who, mode=given["mode"]))


@_operation("Change how strictly a guardrail applies.", required=("assignment_id",), assignment_id=ASSIGNMENT, mode=MODE,
            enabled=_flag("False: it does not apply."), priority={"type": "integer", "description": "A lower number is checked first."})
async def guardrail_assignment_update(nexus, given):
    before, name = await _assignment(nexus, given["assignment_id"])
    body = {key: given[key] for key in ("mode", "enabled", "priority") if key in given}
    if not body:
        raise _wrong("Send at least one value that changes.")
    after = before | body
    weaker = before["enabled"] and (not after["enabled"] or _STRENGTH.get(after["mode"], 0) < _STRENGTH.get(before["mode"], 0))
    return Plan(f"Change how “{name}” applies", (("PATCH", f"/guardrails/assignments/{part(given['assignment_id'])}", body),),
                tuple((key.capitalize(), f"{_shown(before[key])} → {_shown(value)}") for key, value in body.items()),
                "The check becomes weaker." if weaker else None)


@_operation("Stop applying a guardrail at one place.", required=("assignment_id",), assignment_id=ASSIGNMENT)
async def guardrail_assignment_delete(nexus, given):
    _item, name = await _assignment(nexus, given["assignment_id"])
    return Plan(f"Stop applying “{name}”", (("DELETE", f"/guardrails/assignments/{part(given['assignment_id'])}", None),), (), DELETES)


@_operation("Create a group of agents for guardrails. For a group in the lists of the person, use agent_group_set.", required=("name",),
            name=_text("Its name."), description=_text("What it is for."), agent_ids=_list({"type": "string"}, "Its agents."))
async def group_create(nexus, given):
    return Plan(f"Create the guardrail group “{given['name']}”",
                (("POST", "/guardrails/groups", {name: given[name] for name in ("name", "description") if name in given}),
                 *(("POST", "/guardrails/groups/{group_id}/members", {"agent_id": agent}) for agent in dict.fromkeys(given.get("agent_ids", ())))),
                _facts(agents=", ".join(given.get("agent_ids", ())) or None))


@_operation("Rename a guardrail group, or add and remove its agents.", required=("group_id",), group_id=GROUP, name=_text("Its name."),
            description=_text("What it is for."), add=_list({"type": "string"}, "Agents that enter."), remove=_list({"type": "string"}, "Agents that leave."))
async def group_update(nexus, given):
    path = f"/guardrails/groups/{part(given['group_id'])}"
    before = await nexus("GET", path)
    header = {name: given[name] for name in ("name", "description") if name in given}
    calls = ([("PATCH", path, header)] if header else []) + [
        ("POST", path + "/members", {"agent_id": agent}) for agent in dict.fromkeys(given.get("add", ()))] + [
        ("DELETE", f"{path}/members/{part(agent)}", None) for agent in dict.fromkeys(given.get("remove", ()))]
    if not calls:
        raise _wrong("Send at least one value that changes.")
    return Plan(f"Change the guardrail group “{before['name']}”", tuple(calls),
                _facts(**header, add=", ".join(given.get("add", ())) or None, remove=", ".join(given.get("remove", ())) or None),
                "The guardrails of the group no longer apply to the agents that leave." if given.get("remove") else None)


@_operation("Delete a guardrail group. Its agents stay.", required=("group_id",), group_id=GROUP)
async def group_delete(nexus, given):
    path = f"/guardrails/groups/{part(given['group_id'])}"
    return Plan(f"Delete the guardrail group “{(await nexus('GET', path))['name']}”", (("DELETE", path, None),), (), DELETES)


# -- communication style ---------------------------------------------------------

STYLE_ID = _text("The style_id from styles_list.")


@_operation("List the communication styles.", reads=True)
async def styles_list(nexus, given):
    found = []
    for item in (await nexus("GET", "/comm-presets"))["items"]:
        latest = _latest(await nexus("GET", f"/comm-presets/{part(item['preset_id'])}")) or {}
        found.append({"style_id": item["preset_id"], "name": item["name"], "description": item["description"], "content": latest.get("content")})
    return {"styles": found}


@_operation("Create a communication style.", required=("name", "content"), name=_text("Its name."), description=_text("What it is for."), content=STYLE)
async def style_create(nexus, given):
    return Plan(f"Create the style “{given['name']}”",
                (("POST", "/comm-presets", {name: given[name] for name in ("name", "description") if name in given}),
                 ("POST", "/comm-presets/{preset_id}/versions", {"content": given["content"]})), _facts(**given["content"]))


@_operation("Change a communication style. content replaces the present one.", required=("style_id",), style_id=STYLE_ID,
            name=_text("Its name."), description=_text("What it is for."), content=STYLE)
async def style_update(nexus, given):
    path = f"/comm-presets/{part(given['style_id'])}"
    header = {name: given[name] for name in ("name", "description") if name in given}
    calls = ([("PATCH", path, header)] if header else []) + (
        [("POST", path + "/versions", {"content": given["content"]})] if "content" in given else [])
    if not calls:
        raise _wrong("Send at least one value that changes.")
    return Plan(f"Change the style “{(await nexus('GET', path))['name']}”", tuple(calls), _facts(**header, **given.get("content", {})))


@_operation("Delete a communication style.", required=("style_id",), style_id=STYLE_ID)
async def style_delete(nexus, given):
    path = f"/comm-presets/{part(given['style_id'])}"
    return Plan(f"Delete the style “{(await nexus('GET', path))['name']}”", (("DELETE", path, None),), (), DELETES)


@_operation("Choose how an agent writes: a style, or own content. Without both the agent has no style.", required=("agent_id",),
            agent_id=AGENT, style_id=STYLE_ID, content=STYLE)
async def agent_style_set(nexus, given):
    found = await _agent(nexus, given["agent_id"])
    if given.get("style_id") and given.get("content"):
        raise _wrong("Send style_id or content, not both.")
    body = {"global": {"preset_id": given["style_id"], "mode": "latest"}} if given.get("style_id") else {"inline": given.get("content")}
    name = (await nexus("GET", f"/comm-presets/{part(given['style_id'])}"))["name"] if given.get("style_id") else None
    return Plan(f"Set how “{_called(found)}” writes", (("PUT", f"/agents/{part(given['agent_id'])}/communication", body),),
                _facts(style=name, **given.get("content") or {}) or (("Style", "nothing"),))


# -- the platform ------------------------------------------------------------------

#: Only the person changes it, at the computer of Nexus. ``PATCH /settings`` refuses the Administrator too.
_MOBILE = "mobile_app_enabled"


async def _settings(nexus) -> list[dict]:
    return [item for item in (await nexus("GET", "/settings"))["items"] if item["editable"] and item["key"] != _MOBILE]


@_operation("List the settings of Nexus with their meaning and values.", reads=True)
async def settings_list(nexus, given):
    return {"settings": [{name: item[name] for name in ("key", "description", "value", "default", "choices", "min", "max", "requires_restart")}
                         for item in await _settings(nexus)]}


@_operation("Change settings of Nexus.", required=("values",), values={"type": "object", "minProperties": 1, "description": "{key: value} from settings_list."})
async def settings_set(nexus, given):
    before = {item["key"]: item["value"] for item in await _settings(nexus)}
    if unknown := sorted(set(given["values"]) - set(before)):
        raise _wrong(f"These settings do not exist: {', '.join(unknown)}.")
    changed = {key: value for key, value in given["values"].items() if value != before[key]}
    if not changed:
        raise _wrong("Nexus already has these values.")
    return Plan("Change the settings of Nexus", (("PATCH", "/settings", changed),),
                tuple((key, f"{_shown(before[key])} → {_shown(value)}") for key, value in changed.items()), EVERYBODY)


@_operation("List the other computers that are connected to Nexus.", reads=True)
async def computers_list(nexus, given):
    return {"computers": [{"computer_id": item["id"], "name": item["name"], "online": item["online"], "platform": item["platform"],
                           "agents": item["agents"]} for item in (await nexus("GET", "/consoles/machines"))["machines"] if not item["removed"]]}


COMPUTER_ID = _text("The computer_id from computers_list.")


@_operation("Rename another computer.", required=("computer_id", "name"), computer_id=COMPUTER_ID, name=_text("Its name.", minLength=1, maxLength=40))
async def computer_rename(nexus, given):
    before = await _computer(nexus, given["computer_id"])
    return Plan(f"Rename the computer “{before['name']}” to “{given['name']}”",
                (("PATCH", f"/consoles/machines/{part(given['computer_id'])}", {"name": given["name"]}),))


@_operation("Disconnect another computer. Its agents cannot work until it connects again.", required=("computer_id",), computer_id=COMPUTER_ID)
async def computer_remove(nexus, given):
    before = await _computer(nexus, given["computer_id"])
    return Plan(f"Remove the computer “{before['name']}”", (("DELETE", f"/consoles/machines/{part(given['computer_id'])}", None),),
                _facts(agents=before["agents"]), DELETES)


class NexusAdministration:
    """The port that ``application.administrator`` uses."""

    def __init__(self, rest: Rest) -> None:
        self._rest = rest

    @staticmethod
    def _get(name: str) -> Operation:
        if name not in OPERATIONS:
            raise OktoNexusError(ErrorCode.NOT_FOUND, f"There is no operation {name!r}.", {})
        return OPERATIONS[name]

    def reads(self, name: str) -> bool:
        return self._get(name).reads

    async def read(self, name: str, arguments: dict[str, Any]) -> Any:
        return await self._get(name).run(self._rest, arguments)

    async def plan(self, name: str, arguments: dict[str, Any]) -> Plan:
        return await self._get(name).run(self._rest, arguments)

    async def carry_out(self, plan: Plan) -> Any:
        return await self._rest.run(plan.calls)
