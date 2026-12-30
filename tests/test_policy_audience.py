"""The audience of a policy holds everywhere: messages, work, events and the list of agents."""

from __future__ import annotations

import json

import pytest

from okto_nexus.adapters.inbound.mcp.tools.artifacts import (
    build_service as build_artifacts,
)
from okto_nexus.adapters.inbound.mcp.tools.events import build_service as build_events
from okto_nexus.adapters.inbound.mcp.tools.handoff import (
    build_service as build_handoffs,
)
from okto_nexus.adapters.inbound.mcp.tools.identity import (
    build_service as build_identity,
)
from okto_nexus.adapters.inbound.mcp.tools.inbox import build_service as build_inbox
from okto_nexus.adapters.inbound.mcp.tools.messages import (
    build_service as build_messages,
)
from okto_nexus.application.policy_catalog import PolicyCatalogService
from okto_nexus.bootstrap.dependencies import bootstrap
from okto_nexus.errors import ErrorCode, OktoNexusError

GROUP, OTHERS = ("claude", "pi", "wclaude"), ("gemini", "crypto")
PRIVATE = {"grupo": ["claude-privado"]}


class World:
    """Three agents that only know each other, as a person asked the Administrator for."""

    def __init__(self, tmp_path):
        self.deps, self.root = bootstrap({}, ["--home", str(tmp_path / "home"), "--embedding-mode", "off"]), str(tmp_path)
        repos = self.deps.repos
        self.policies = PolicyCatalogService(connection_factory=self.deps.connection_factory, policies=repos.policies,
                                             policy_bindings=repos.policy_bindings, agents=repos.agents)
        self.messages, self.handoffs = build_messages(self.deps), build_handoffs(self.deps)
        self.identity, self.events, self.inbox = build_identity(self.deps), build_events(self.deps), build_inbox(self.deps)
        self.artifacts = build_artifacts(self.deps)
        with self.deps.connection_factory.unit_of_work() as uow:
            repos.capability_catalog.ensure(uow, name="code")
            for name in GROUP + OTHERS:
                repos.agents.upsert(uow, agent_id=name, role="worker", capabilities=["code"])
                if name in GROUP:
                    repos.agents.set_tags(uow, agent_id=name, tags=PRIVATE)
        self.closed = [self.policy(direction, {direction: PRIVATE}) for direction in ("inbound", "outbound")]

    def policy(self, name, *audiences):
        policy = self.policies.create(name=name)["policy_id"]
        for audience in audiences:
            self.publish(policy, audience)
        return policy

    def publish(self, policy, audience):
        self.policies.publish_version(policy_id=policy, audience=audience, governance=[])

    def bind(self, *names, policies=None, **more):
        for name in names:
            self.policies.set_agent_bindings(agent_id=name, globals_=[
                item if isinstance(item, dict) else {"policy_id": item, "mode": "latest"}
                for item in (self.closed if policies is None else policies)], **more)

    def send(self, sender, recipient, **more):
        target = recipient if isinstance(recipient, dict) else {"strategy": "direct", "agent_id": recipient}
        return self.messages.create_message(project_root=self.root, from_agent_id=sender, body="Hi", target=target, **more)

    def reaches(self, sender, recipient):
        try:
            return self.send(sender, recipient)["recipients"] == [recipient]
        except OktoNexusError as error:
            assert error.code == ErrorCode.PERMISSION_DENIED and "claude-privado" not in json.dumps([error.message, error.details])
            return False

    def sees(self, viewer):
        return {item["agent_id"] for item in self.identity.agent_list(caller_agent_id=viewer)}

    def offer(self, sender, target, **more):
        return self.handoffs.handoff_create(project_root=self.root, from_agent_id=sender, target=target, payload="Work",
                                            **{"visibility": "eligible", **more})["handoff_id"]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_an_isolated_group_and_the_others_do_not_reach_each_other(world):
    world.bind(*GROUP)
    for sender in GROUP + OTHERS:
        for recipient in GROUP + OTHERS:
            assert world.reaches(sender, recipient) == ((sender in GROUP) == (recipient in GROUP)), (sender, recipient)


def test_an_isolated_group_and_the_others_do_not_see_each_other(world):
    world.bind(*GROUP)
    for group in (GROUP, OTHERS):
        for viewer in group:
            assert world.sees(viewer) == {*group, "operator"}
    with pytest.raises(OktoNexusError) as hidden:
        world.identity.agent_get(agent_id="claude", caller_agent_id="gemini")
    with pytest.raises(OktoNexusError) as absent:
        world.identity.agent_get(agent_id="nobody", caller_agent_id="gemini")
    assert (hidden.value.code, hidden.value.message) == (absent.value.code, absent.value.message)
    world.send("claude", "pi")
    seen = {viewer: {event["actor_agent_id"] for event in world.events.event_get(
        project_root=world.root, agent_id=viewer, stream="workspace")["events"]} for viewer in ("gemini", "pi")}
    assert "claude" not in seen["gemini"] and "claude" in seen["pi"]


def test_the_person_reaches_every_agent_and_every_agent_answers(world):
    world.bind(*GROUP)
    world.bind("operator", policies=[world.closed[1]])
    for name in GROUP + OTHERS:
        assert world.reaches("operator", name) and world.reaches(name, "operator")
    handoff = world.offer("operator", {"strategy": "direct", "agent_id": "claude"})
    world.handoffs.handoff_claim(project_root=world.root, handoff_id=handoff, agent_id="claude")
    done = world.handoffs.handoff_complete(project_root=world.root, handoff_id=handoff, agent_id="claude", result="Done")
    assert done["notified"] == ["operator"]


@pytest.mark.parametrize("target", [
    {"strategy": "role", "role": "worker"}, {"strategy": "capability", "capability": "code"},
    {"strategy": "mixed", "rules": [{"strategy": "role", "role": "worker"}, {"strategy": "capability", "capability": "code"}]}])
def test_a_group_message_stays_on_its_side(world, target):
    world.bind(*GROUP)
    assert set(world.send("gemini", target)["recipients"]) - {"gemini"} == {"crypto"}
    assert set(world.send("claude", target)["recipients"]) - {"claude"} == {"pi", "wclaude"}


def test_work_stays_on_its_side(world):
    world.bind(*GROUP)
    for sender, recipient in (("gemini", "claude"), ("claude", "gemini")):
        with pytest.raises(OktoNexusError):
            world.offer(sender, {"strategy": "direct", "agent_id": recipient})
    handoff = world.offer("gemini", {"strategy": "role", "role": "worker"}, visibility="public")
    assert not world.handoffs.handoff_list_available(project_root=world.root, agent_id="pi")["handoffs"]
    with pytest.raises(OktoNexusError):
        world.handoffs.handoff_claim(project_root=world.root, handoff_id=handoff, agent_id="pi")
    assert world.handoffs.handoff_claim(project_root=world.root, handoff_id=handoff, agent_id="crypto")["claimed_by"] == "crypto"


def test_a_rule_that_is_newer_than_the_message_also_stops_the_answer_and_the_receipt(world):
    first = world.send("claude", "gemini")["message_id"]
    world.bind(*GROUP)
    [pulled] = world.inbox.pull(agent_id="gemini")["messages"]
    assert pulled["message_id"] == first
    world.inbox.ack(agent_id="gemini", message_ids=[first])
    assert world.inbox.count(agent_id="claude")["unread"] == 0
    with pytest.raises(OktoNexusError):
        world.send("gemini", "claude", parent_message_id=first)


def test_every_policy_must_permit_and_the_present_version_counts(world):
    team = world.policy("team", None, {"inbound": {"team": ["core"]}})
    pinned = {"policy_id": team, "mode": "pinned", "pinned_version": 1}
    world.bind("claude", policies=[pinned])
    assert world.reaches("gemini", "claude")
    world.bind("claude", policies=[team])
    assert not world.reaches("gemini", "claude")
    world.publish(team, None)
    assert world.reaches("gemini", "claude")
    world.bind("claude", policies=[team, world.closed[0]])
    assert not world.reaches("gemini", "claude") and world.reaches("pi", "claude")
    world.bind("claude", policies=[], inline={"audience": {"inbound": {"team": ["core"]}}, "governance": []})
    assert not world.reaches("pi", "claude")
    world.bind("claude", policies=[])
    assert world.reaches("gemini", "claude")
    empty = world.policies.create(name="no version yet")["policy_id"]
    world.bind("claude", policies=[empty])
    assert world.reaches("gemini", "claude")


def test_the_query_and_the_domain_choose_the_same_audiences(world):
    from okto_nexus.domain.policy import resolve_effective_sources

    both = world.policy("both", {"inbound": PRIVATE}, {"outbound": PRIVATE}, None, {"inbound": {"a": ["1"]}, "outbound": {"b": ["2"]}})
    choices = [[], [both], [{"policy_id": both, "mode": "pinned", "pinned_version": 2}],
               [{"policy_id": both, "mode": "pinned", "pinned_version": 3}], [both, *world.closed]]
    for policies in choices:
        for inline in (None, {"audience": {"inbound": {"c": ["3"]}}, "governance": []}, {"audience": None, "governance": []}):
            world.bind("claude", policies=policies, inline=inline)
            repos = world.deps.repos
            with world.deps.connection_factory.unit_of_work(write=False) as uow:
                bindings = repos.policy_bindings.list_for_agent(uow, agent_id="claude")
                versions = repos.policies.versions_for(uow, policy_ids=[item["policy_id"] for item in bindings if item.get("policy_id")])
                expected = [source.audience for source in resolve_effective_sources(bindings, versions) if source.audience]
                found = repos.agents.get(uow, "claude").policy_audiences
                listed = next(agent for agent in repos.agents.list(uow) if agent.agent_id == "claude").policy_audiences
            key = lambda audience: json.dumps(audience, sort_keys=True)  # noqa: E731
            assert sorted(found, key=key) == sorted(expected, key=key) and listed == found


def test_a_new_rule_examines_the_waiting_work_again(world):
    def generation():
        with world.deps.connection_factory.unit_of_work(write=False) as uow:
            return uow.connection.execute("SELECT wake_generation FROM handoff_runtime_schedule_scan").fetchone()[0]

    before = generation()
    world.bind("claude")
    bound = generation()
    world.publish(world.closed[0], None)
    published = generation()
    world.bind("claude", policies=[])
    assert before < bound < published < generation()


def test_an_agent_always_reaches_itself(world):
    world.bind("gemini")
    assert world.reaches("gemini", "gemini") and "gemini" in world.sees("gemini") and not world.reaches("gemini", "crypto")


def allow(world, name, **groups):
    with world.deps.connection_factory.unit_of_work() as uow:
        world.deps.repos.agents.set_permissions(uow, agent_id=name, permissions=groups, preset_id=None)


def with_each(world, viewer):
    fields = ("you_can", "needs_approval", "can_answer_you")
    listed = {item["agent_id"]: {key: item[key] for key in fields if key in item}
              for item in world.identity.agent_list(caller_agent_id=viewer)}
    for name, found in listed.items():  # One agent alone says the same.
        one = world.identity.agent_get(agent_id=name, caller_agent_id=viewer)
        assert {key: one[key] for key in fields if key in one} == found
    return listed


BOTH = {"you_can": ["message_create", "handoff_create"]}


def test_the_list_says_what_the_caller_can_do_with_each_agent(world):
    assert with_each(world, "gemini") == {name: BOTH for name in (*GROUP, "crypto", "operator")} | {"gemini": {}}
    allow(world, "crypto", handoffs={"work": False})
    allow(world, "pi", messages={"send_direct": False})
    seen = with_each(world, "gemini")
    assert seen["crypto"] == {"you_can": ["message_create"]} and seen["pi"] == BOTH | {"can_answer_you": False}
    allow(world, "gemini", messages={"send_direct": False}, handoffs={"create": False})
    assert {tuple(item["you_can"]) for name, item in with_each(world, "gemini").items() if name != "gemini"} == {()}
    with world.deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agents SET is_active = 0 WHERE agent_id = 'crypto'")
    assert with_each(world, "claude")["crypto"]["you_can"] == []


def test_the_list_follows_the_rules_of_the_caller(world):
    def rules(*kinds):
        return {"audience": None, "governance": [
            {"action": action, "limit_kind": kind, "limit_value": None, "window": None} for action, kind in kinds]}

    world.bind("gemini", policies=[], inline=rules(("message_create", "deny"), ("handoff_create", "require_approval")))
    world.deps.config.feature_hitl = False
    assert with_each(world, "gemini")["crypto"] == {"you_can": ["handoff_create"]}
    world.deps.config.feature_hitl = True
    assert with_each(world, "gemini")["crypto"] == {"you_can": ["handoff_create"], "needs_approval": ["handoff_create"]}
    assert with_each(world, "crypto")["gemini"] == BOTH
    world.bind("gemini", policies=[], inline=rules(("broadcast", "deny")))
    assert with_each(world, "gemini")["crypto"] == BOTH


def test_the_list_says_when_the_other_agent_cannot_answer(world):
    world.bind("claude", policies=[world.closed[0]])  # Others cannot write to it, and it can write to them.
    assert "claude" not in with_each(world, "gemini")
    assert with_each(world, "claude")["gemini"] == BOTH | {"can_answer_you": False}
    assert with_each(world, "claude")["pi"] == BOTH


def test_a_caller_without_identity_gets_no_context(world):
    assert not any("you_can" in item for item in world.identity.agent_list())


def test_no_agent_reads_the_audience_of_another(world):
    world.bind(*GROUP)
    assert "claude-privado" not in json.dumps([
        {key: value for key, value in item.items() if key != "tags"} for item in world.identity.agent_list(caller_agent_id="pi")])
    assert not any("audience" in key for item in world.identity.agent_list(caller_agent_id="pi") for key in item)
