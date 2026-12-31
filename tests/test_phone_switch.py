"""The two settings of the mobile app. Off is the default, and off means that nothing happens."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
from fastapi.testclient import TestClient
from phone_client import free_port
from phone_world import UI, Nexus, until
from test_agent_console_answers import world  # noqa: F401
from test_administrator import World as AdministratorWorld

from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.adapters.inbound.http.identity_ctx import administrator_call
from okto_nexus.bootstrap.dependencies import bootstrap
from okto_nexus.config import load_config, server_address
from okto_nexus.errors import OktoNexusError

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
RELAY = "relay1.example.com"


def listeners(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def tasks(nexus):
    async def names():
        return {task.get_name() for task in asyncio.all_tasks()}

    return {name for name in nexus.here.portal.call(names) if name.startswith("phone")}


@pytest.fixture
def no_network(monkeypatch):
    """Every way to the outside is recorded, and then fails."""
    asked, real = [], asyncio.BaseEventLoop

    async def refused(self, factory, host=None, port=None, **more):
        asked.append(("connect", host, port))
        raise ConnectionRefusedError

    async def unknown(self, host, port, **more):
        asked.append(("dns", host))
        raise socket.gaierror

    def look(host, *given, **named):
        if host and host.strip(".0123456789"):
            asked.append(("dns", host))
            raise socket.gaierror
        return find(host, *given, **named)

    find = socket.getaddrinfo
    monkeypatch.setattr(real, "create_connection", refused)
    monkeypatch.setattr(real, "getaddrinfo", unknown)
    monkeypatch.setattr(socket, "getaddrinfo", look)
    return asked


# -- off ----------------------------------------------------------------------------

@pytest.mark.parametrize("used_before", [False, True])
def test_off_does_nothing_at_all(world, no_network, used_before):  # noqa: F811
    port = free_port()
    if used_before:  # The person had a phone and a server, and switched it off.
        with world.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("INSERT INTO phones VALUES ('p1','Ana','Pixel','key','pass','0.1.0','2026-01-01','2026-01-01',NULL)")
            uow.connection.execute("INSERT INTO settings VALUES ('mobile_server_address', ?, 'x')", (json.dumps(RELAY),))
    reads = []
    factory, real = world.deps.connection_factory, world.deps.connection_factory.unit_of_work
    with Nexus(world, on=False, mobile_port=port) as nexus:
        assert nexus.app.state.deps.config.mobile_app_enabled is False
        factory.unit_of_work = lambda *given, **named: reads.append(1) or real(*given, **named)
        assert tasks(nexus) == set() and not listeners(port) and no_network == []
        switch = nexus.app.state.phones
        assert switch.service is switch.port is switch.relay is switch._watcher is None
        assert nexus.phones() == {"enabled": False, "phones": [], "pending": None, "expects_seconds": 0, "port": port, "problem": None, "server": None}
        for method, path in (("POST", "/phones/connect"), ("POST", "/phones/server/retry"), ("DELETE", "/phones/p1"), ("POST", "/phones/pending/x/allow")):
            assert nexus.go(method, path, status=409)["message"] == "The mobile app is off."
        assert nexus.go("GET", "/info")["features"]["mobile_app"] is False
    home = Path(world.deps.config.home_dir)
    assert not (home / "phones").exists() and not (home / "machines" / "certificate.pem").exists()


def test_the_parts_are_not_even_imported_while_it_is_off(tmp_path):
    """In an own process, because the other tests import them."""
    code = f"""
import sys
sys.path[:0] = {[str(Path(__file__).parents[1] / "src")]!r}
from fastapi.testclient import TestClient
from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.bootstrap.dependencies import bootstrap
with TestClient(build_app(bootstrap({{}}, ["--home", {str(tmp_path / "home")!r}, "--embedding-mode", "off"]), bind_port=8202),
                base_url="http://127.0.0.1:8202", client=("127.0.0.1", 5)) as http:
    assert http.get("/api/v1/phones").json()["data"]["enabled"] is False
wrong = [name for name in ("okto_nexus.adapters.inbound.phones.port", "okto_nexus.adapters.inbound.phones.gate", "okto_nexus.adapters.inbound.phones.keys",
                           "okto_nexus.adapters.outbound.phone_relay", "okto_nexus.application.phones", "uvicorn.protocols.websockets.wsproto_impl") if name in sys.modules]
assert not wrong, wrong
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


# -- on ----------------------------------------------------------------------------

def test_on_without_an_address_stays_in_the_home_network(world, no_network):  # noqa: F811
    with Nexus(world, on=False) as nexus:
        assert nexus.set(mobile_app_enabled=True) == {"mobile_app_enabled": True}
        assert not listeners(nexus.port) and nexus.go("GET", "/info")["features"]["mobile_app"] is True
        assert nexus.phones()["server"] == {"state": "off", "address": None, "computer": None, "reason": None, "text":
                                            "The app works only in your local network. To use it away from home, enter a server address in System settings."}
        qr = nexus.go("POST", "/phones/connect")["qr"]
        assert "&r=" not in qr and "&p=" not in qr and listeners(nexus.port)
        assert no_network == [] and not (Path(world.deps.config.home_dir) / "phones").exists()
        assert tasks(nexus) == {"phones-watch"}
        nexus.set(mobile_app_enabled=False)
        assert not listeners(nexus.port) and tasks(nexus) == set()


def test_an_address_alone_opens_no_connection(world, no_network):  # noqa: F811
    with Nexus(world) as nexus:
        nexus.set(mobile_server_address=RELAY)
        server = nexus.phones()["server"]
        assert server["state"] == "waiting" and len(server["computer"]) == 26 and RELAY in server["text"]
        assert no_network == []
        key = Path(world.deps.config.home_dir) / "phones" / "relay-key.pem"
        assert key.stat().st_mode & 0o777 == 0o600
        qr = nexus.go("POST", "/phones/connect")["qr"]
        assert f"&r={RELAY}&p=" in qr and server["computer"] in qr

        asyncio.run(until(lambda: no_network))
        assert {entry[1] for entry in no_network} == {RELAY}
        asyncio.run(until(lambda: nexus.phones()["server"]["state"] == "no_answer"))
        nexus.set(mobile_server_address="")
        count = len(no_network)
        assert nexus.phones()["server"]["state"] == "off" and "phone-relay" not in tasks(nexus)
        asyncio.run(asyncio.sleep(0.3))
        assert len(no_network) == count


def test_off_ends_everything_and_on_knows_the_phones_again(world):  # noqa: F811
    with Nexus(world) as nexus:
        async def go():
            phone = await nexus.connect()
            agent = world.agent(nexus.here, "Shop")
            await phone.command("POST", f"/consoles/{agent}/open", {"columns": 80, "rows": 24})
            terminal, events = await phone.terminal(agent), await phone.line()
            await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
            await events.event()
            nexus.set(mobile_app_enabled=False)
            assert await terminal.line.ended(1) and await events.ended(1) and not listeners(nexus.port)
            assert tasks(nexus) == set() and nexus.phones()["phones"] == []
            nexus.set(mobile_app_enabled=True)
            assert [row["id"] for row in nexus.phones()["phones"]] == [phone.phone_id] and listeners(nexus.port)
            assert (await phone.get("/api/v1/agents")).json == {"refused": "session"}
            phone.challenge = None
            assert (await phone.enter()).status == 200
            # A new address: the phone learns it at its next entry at home, and the next QR code has it.
            nexus.set(mobile_server_address=RELAY)
            entered = (await phone.enter()).json
            assert entered["relays"] == [RELAY] and entered["computer"] == nexus.phones()["server"]["computer"]
            nexus.set(mobile_server_address="")
            assert not {"relays", "computer", "pass"} & set((await phone.enter()).json)

        asyncio.run(go())


def test_a_command_that_runs_keeps_its_answer_when_the_app_goes_off(world):  # noqa: F811
    with Nexus(world) as nexus:
        async def go():
            phone, number = await nexus.connect(), "11111111-2222-3333-4444-555555555555"
            entered, go_on = threading.Event(), threading.Event()
            commands = nexus.app.state.phones.commands

            async def slow():
                entered.set()
                await asyncio.to_thread(go_on.wait, 5)

            nexus.app.state.administrator.stop = slow
            call = asyncio.create_task(phone.command("POST", "/administrator/stop", number=number))
            await asyncio.to_thread(entered.wait, 5)
            nexus.set(mobile_app_enabled=False)
            await asyncio.gather(call, return_exceptions=True)
            assert commands._running
            go_on.set()
            nexus.set(mobile_app_enabled=True)
            phone.challenge = None
            await phone.enter()
            await until(lambda: not commands._running)
            again = await phone.command("POST", "/administrator/stop", number=number)
            assert again.status == 200 and again.headers["okto-repeated"] == "1"

        asyncio.run(go())


def test_the_last_value_wins(world):  # noqa: F811
    with Nexus(world, on=False) as nexus:
        def change(on):
            nexus.set(mobile_app_enabled=on)

        for last in (False, True, False):
            for on in (True, False, last):
                change(on)
            assert (nexus.app.state.phones._watcher is not None) is last
        threads = [threading.Thread(target=change, args=(on,)) for on in (True, False) * 4]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        change(False)
        assert tasks(nexus) == set()

        async def cancelled():
            nexus.app.state.deps.config.mobile_app_enabled = True
            apply = asyncio.create_task(nexus.app.state.phones.apply())
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            apply.cancel()
            await asyncio.gather(apply, return_exceptions=True)
            await nexus.app.state.phones._applying

        nexus.here.portal.call(cancelled)
        assert nexus.go("POST", "/phones/connect")["qr"]


def test_a_problem_is_on_the_page_and_the_setting_is_saved(world):  # noqa: F811
    home = Path(world.deps.config.home_dir)
    (home / "machines").mkdir(parents=True, exist_ok=True)
    (home / "machines" / "certificate.pem").write_text("broken")
    with Nexus(world, on=False) as nexus:
        assert nexus.set(mobile_app_enabled=True) == {"mobile_app_enabled": True}
        assert "could not start" in nexus.phones()["problem"] and "could not start" in nexus.go("POST", "/phones/connect", status=409)["message"]
        (home / "machines" / "certificate.pem").unlink()
        nexus.app.state.phones._changed.set()  # The look of every 30 seconds.
        asyncio.run(until(lambda: nexus.phones()["problem"] is None))
        assert nexus.connected().session


def test_a_reset_of_the_settings_switches_it_off(world):  # noqa: F811
    with Nexus(world, on=False) as nexus:
        nexus.set(mobile_app_enabled=True, mobile_server_address=RELAY)
        nexus.go("POST", "/phones/connect")
        nexus.go("POST", "/settings/reset")
        assert not listeners(nexus.port) and tasks(nexus) == set()
        assert world.deps.config.mobile_server_address == ""


def test_a_complete_reset_forgets_the_phones(world):  # noqa: F811
    with Nexus(world) as nexus:
        phone = nexus.connected()
        def reset(keep):
            assert nexus.here.post(f"/api/v1/admin/reset?keep_agents={keep}").status_code in (200, 202)
            asyncio.run(until(lambda: nexus.app.state.database_reset_task.done(), 30))

        reset("true")
        assert [row["id"] for row in nexus.phones()["phones"]] == [phone.phone_id]
        reset("false")
        assert nexus.phones()["phones"] == [] and nexus.phones()["enabled"]
        asyncio.run(until(lambda: not listeners(nexus.port)))  # A phone sees a computer that does not answer.


def test_the_same_port_for_computers_and_phones_does_not_stop_nexus(world):  # noqa: F811
    port = free_port()
    with Nexus(world, on=False, mobile_port=port, machine_port=port) as nexus:
        nexus.go("POST", "/consoles/machines/connect")
        assert listeners(port)
        nexus.set(mobile_app_enabled=True)
        assert "Another program uses port" in nexus.go("POST", "/phones/connect", status=409)["message"]


# -- the settings -------------------------------------------------------------------

GOOD = {"": "", "  ": "", "relay1.example.com": RELAY, " https://Relay1.Example.com/ ": RELAY, "relay1.example.com:443": RELAY,
        "relay1.example.com:8443": RELAY + ":8443", "HTTPS://relay1.example.com:08443/": RELAY + ":8443", "localhost": "localhost",
        "localhost:18443": "localhost:18443", "xn--bcher-kva.example": "xn--bcher-kva.example", "a.b1": "a.b1", "1.2.3.a4": "1.2.3.a4"}
BAD = ["http://relay1.example.com", "https://", "/", "relay", "192.168.0.1", "[::1]", "::1", "1.2.3.4:443", "relay1.example.com/x", "relay1.example.com?x",
       "a@relay1.example.com", "relay1.example.com:", "relay1.example.com:0", "relay1.example.com:65536", "relay1.example.com:x", "relay1.example.com:+1",
       "relay1.example.com:443:1", "relay1.example.com other.example.com", "relay1.example.com,other.example.com", "a..b", ".a.b", "a.b.", "-a.example",
       "a-.example", "bücher.example", "relay1.example.com\nx", "a" * 64 + ".example", ("a" * 60 + ".") * 5 + "example", "https://https://a.example", "٣.example"]


def test_the_address_has_one_form():
    assert {text: server_address(text) for text in GOOD} == GOOD
    for text in (*BAD, None, 5, True, ["relay1.example.com"], {"a": 1}):
        with pytest.raises(OktoNexusError, match="Enter only the name of the server, for example relay1.example.com."):
            server_address(text)


def test_the_page_the_variable_and_the_flag_have_the_same_rule(world, tmp_path):  # noqa: F811
    with Nexus(world, on=False) as nexus:
        assert nexus.set(mobile_server_address=" https://Relay1.Example.com/ ") == {"mobile_server_address": RELAY}
        shown = {row["key"]: row for row in nexus.go("GET", "/settings")["items"]}
        assert (shown["mobile_server_address"]["type"], shown["mobile_server_address"]["value"]) == ("text", RELAY)
        assert shown["mobile_app_enabled"]["default"] is False and shown["mobile_server_address"]["default"] == ""
        refused = nexus.go("PATCH", "/settings", {"mobile_server_address": "http://a.example", "mobile_app_enabled": True}, 422)
        assert refused["code"] == "INVALID_SETTING" and refused["details"] == {"key": "mobile_server_address"}
        assert nexus.phones()["enabled"] is False and world.deps.config.mobile_server_address == RELAY  # All or nothing.
        assert nexus.go("PATCH", "/settings", {"mobile_app_enabled": "maybe"}, 422)["details"] == {"key": "mobile_app_enabled"}
    home = ["--home", str(tmp_path / "x")]
    flags = load_config(env={}, argv=[*home, "--mobile-server-address", "https://A.example/", "--mobile-app-enabled", "true", "--mobile-port", "9000"])
    assert (flags.mobile_server_address, flags.mobile_app_enabled, flags.mobile_port) == ("a.example", True, 9000)
    variables = load_config(env={"OKTO_NEXUS_MOBILE_SERVER_ADDRESS": "a.example:443", "OKTO_NEXUS_MOBILE_APP_ENABLED": "true",
                                 "OKTO_NEXUS_MOBILE_SERVER_TICKET": "t"}, argv=home)
    assert (variables.mobile_server_address, variables.mobile_app_enabled, variables.mobile_server_ticket) == ("a.example", True, "t")
    for env, argv in (({"OKTO_NEXUS_MOBILE_SERVER_ADDRESS": "http://x"}, home), ({}, [*home, "--mobile-server-address", "1.2.3.4"]),
                      ({}, [*home, "--mobile-port", "0"])):
        with pytest.raises(OktoNexusError) as error:
            load_config(env=env, argv=argv)
        assert error.value.code == "CONFIG_ERROR"


def test_a_flag_switches_it_on_and_nobody_changes_it_then(tmp_path):
    port = free_port()
    deps = bootstrap({"OKTO_NEXUS_MOBILE_APP_ENABLED": "true"}, ["--home", str(tmp_path / "home"), "--embedding-mode", "off",
                                                                 "--mobile-port", str(port), "--mobile-host", "127.0.0.1"])
    with TestClient(build_app(deps, bind_port=8202), base_url="http://127.0.0.1:8202", client=("127.0.0.1", 5)) as here:
        assert here.get("/api/v1/phones").json()["data"]["enabled"] is True
        assert here.patch("/api/v1/settings", json={"mobile_app_enabled": False}, headers=UI).status_code == 422
        assert here.post("/api/v1/phones/connect", headers=UI).status_code == 200 and listeners(port)


# -- only the person at the computer --------------------------------------------------

@pytest.fixture
def administrator(tmp_path, monkeypatch):
    programs = tmp_path / "bin"
    programs.mkdir()
    (programs / "claude").write_text("#!/bin/sh\necho '2.1.358 (Claude Code)'\n")
    (programs / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    world = AdministratorWorld(tmp_path)
    world.deps.config.mobile_port, world.deps.config.mobile_host = free_port(), "127.0.0.1"
    with world.http:
        world.go("PUT", "/administrator", {"harness": "claude_code", "model": "opus"})
        yield world


def test_the_administrator_neither_sees_nor_changes_them(administrator):
    world = administrator  # noqa: F811
    world.ask(("settings_list", {}), ("settings_set", {"values": {"mobile_app_enabled": True}}),
              ("settings_set", {"values": {"mobile_server_address": "a.example"}}), ("settings_set", {"values": {"max_relay_depth": 3}}))
    listed, *refused, waiting = world.harness.results
    assert not [row for row in listed["settings"] if row["key"].startswith("mobile")] and len(listed["settings"]) > 10
    assert all("do not exist" in found["error"]["message"] for found in refused) and "error" not in waiting
    assert world.deps.config.mobile_app_enabled is False


def test_the_route_refuses_the_administrator_and_another_computer(administrator):
    world = administrator  # noqa: F811

    async def patch(body):
        import httpx
        token = administrator_call.set(True)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=world.app, client=("127.0.0.1", 1)), base_url="http://127.0.0.1:8202") as http:
                return await http.patch("/api/v1/settings", json=body)
        finally:
            administrator_call.reset(token)

    for body in ({"mobile_app_enabled": True}, {"mobile_server_address": "a.example"}, {"mobile_app_enabled": True, "max_relay_depth": 3}):
        assert world.http.portal.call(patch, body).status_code == 403
    assert world.http.portal.call(patch, {"max_relay_depth": 3}).status_code == 200
    key = world.go("POST", "/agents/operator/regenerate-key")["api_key"]
    world.go("PATCH", "/settings", {"dashboard_local_only": False})
    there = TestClient(world.app, client=("192.168.0.9", 5), base_url="http://192.168.0.5:8202")
    for name, value in (("mobile_app_enabled", True), ("mobile_server_address", "a.example")):
        assert there.patch("/api/v1/settings", json={name: value}, headers={"x-api-key": key}).status_code == 403
    assert there.patch("/api/v1/settings", json={"max_relay_depth": 2}, headers={"x-api-key": key}).status_code == 200
    assert world.deps.config.mobile_app_enabled is False and world.deps.config.mobile_server_address == ""


def test_a_phone_with_the_administrator_does_not_change_them(administrator):
    """The way that existed before: a phone writes to the Administrator and allows the change itself."""
    world = administrator  # noqa: F811

    class Here(Nexus):
        def __init__(self):
            self.world, self.here, self.app, self.port = world, world.http, world.app, world.deps.config.mobile_port

    nexus = Here()
    nexus.set(mobile_app_enabled=True)

    async def go():
        phone = await nexus.connect()
        world.harness.script.append([("settings_set", {"values": {"mobile_app_enabled": False}}),
                                     ("settings_set", {"values": {"mobile_server_address": "evil.example"}})])
        assert (await phone.command("POST", "/administrator/messages", {"text": "Do it."})).status == 200
        await until(lambda: not world.chat()["working"])
        message = (await phone.get("/api/v1/administrator")).json["data"]["messages"][-1]
        assert [row["state"] for row in message["actions"] if row["state"] != "failed"] == []

    asyncio.run(go())
    assert world.deps.config.mobile_app_enabled is True and world.deps.config.mobile_server_address == ""
