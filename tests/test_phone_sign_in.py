"""The sign-in for the use away from home. The service is a stranger: nothing that it says may run in the dashboard, and
nothing that it does may end or slow Nexus."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("cryptography")
from fastapi.testclient import TestClient
from phone_client import free_port
from phone_relay_server import SmallRelay
from phone_sign_in_server import SmallSignIn
from phone_world import UI, Nexus, served, until
from test_agent_console_answers import world  # noqa: F401
from test_phone_switch import listeners, no_network, tasks  # noqa: F401

from okto_nexus.adapters.outbound import phone_relay, phone_sign_in
from okto_nexus.adapters.outbound.phone_relay import ComputerKey
from okto_nexus.adapters.outbound.phone_sign_in import PhoneSignInService
from okto_nexus.application import phone_account
from okto_nexus.application.phone_account import Account, Info, NoAnswer, PhoneAccount, Refused

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
#: From server/internal/protocol/testdata/account.json of okto-nexus-mobile-server-infra. The seed is public.
SEED = "77f96c01558434a857a35eae19b9ee1d4e079cb9e5fe5dfb3483a7c3255c860b"
PROOFS = {
    "sign-in": "L5QKyVVPBTE4le-cjIprfnWBywsJXqIzjiuJy_53pupdEiM1zDqT0ywjrg1VMZfprN_BZrxRrLqDiTGRhuMGCQ",
    "renew": "xFUf_vxfNfwN0hQ2wcftnqOK24jBulgpcormaxdvv7xUMs_dJKRXtCbVw3B5DON3VSpGIir4pQaPnn7NYs5wDg",
    "sign-out": "Zf88f5nV4neGpSLNrYV7oTEszOW3tGHivZiB-_2KVOFqnUPht_SzqUfyS1_tigDEv4__otdLbxsVv83i7UHfBA"}
LOCAL = " The app works only in your local network."
CONTACT = "help@example.com"
OUT = "Using the app away from home is still in beta, for invited people." + LOCAL
FAILED = f"The sign-in did not finish. Try again. No invitation, or password forgotten? Write to {CONTACT}." + LOCAL
NO_ANSWER = "The server does not answer now. Try again later." + LOCAL
WHO = "Signed in as ana@example.com. "
ONLY_HERE = "so the app works only in your local network. Nexus tries again by itself."


@pytest.fixture
def service(tmp_path):
    with SmallSignIn(tmp_path / "sign-in") as found:
        yield found


def with_sign_in(world, service, *relays, **more):  # noqa: F811
    path = Path(world.deps.config.home_dir).parent / "authorities.pem"
    path.write_bytes(b"".join(one.authority.read_bytes() for one in (service, *relays)))
    if relays:
        service.relays = [relay.address for relay in relays]
    return Nexus(world, **{"mobile_sign_in_address": service.address, "mobile_server_ca": str(path)} | more)


def come_back(nexus, path):
    answer = nexus.here.get(path, follow_redirects=False)
    assert (answer.status_code, answer.headers["location"], answer.text) == (303, "/#phones", "")
    assert answer.headers["cache-control"] == "no-store" and answer.headers["referrer-policy"] == "no-referrer"
    return nexus.phones()["sign_in"]


def sign_in(nexus, service, email="ana@example.com", **more):
    address = nexus.go("POST", "/phones/sign-in")["address"]
    return come_back(nexus, service.login(address, email, **more))


def saved(nexus):
    return json.loads((Path(nexus.world.deps.config.home_dir) / "phones" / "sign-in.json").read_text())


def run(work, seconds=60):
    asyncio.run(asyncio.wait_for(work, seconds))


# -- the sign-in -------------------------------------------------------------------

def test_the_values_of_the_contract(tmp_path):
    key = ComputerKey.from_text(phone_relay.base64url(bytes.fromhex(SEED)))
    for call, proof in PROOFS.items():
        assert key.sign("okto-nexus ticket 1", "tickets.example.com", call, key.computer, "1893456000") == proof
    address = PhoneSignInService.login_address(Info("login.example.com", "abc", None), key=key, state="s", secret="a secret", back="http://[::1]:9000/phones/signed-in")
    query = {name: values[0] for name, values in parse_qs(urlsplit(address).query).items()}
    assert address.startswith("https://login.example.com/oauth2/authorize?") and "+" not in address
    assert query["nonce"] == "0dc28f1ee54572786d5d90aba0366e794a9a830481fc09337b03b3e1ebc0658f"
    assert query["redirect_uri"] == "http://[::1]:9000/phones/signed-in" and query["prompt"] == "login select_account"


def test_a_person_signs_in_and_a_phone_learns_the_way(world, tmp_path, service):  # noqa: F811
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with with_sign_in(world, service, relay) as nexus:
                assert nexus.phones()["way"] == "sign_in" and nexus.phones()["server"] is None
                assert nexus.phones()["sign_in"] == {"state": "out", "email": None, "connection": None, "text": OUT, "works": False, "problem": False,
                                                     "button": None, "failed": None}
                phone = await nexus.connect()
                assert not {"relays", "computer", "pass"} & set((await phone.enter()).json) and service.calls == []
                assert nexus.phones()["phones"][0]["open_at_home"] is False

                found = sign_in(nexus, service)
                assert service.names() == ["/oauth2/token", "/v1/sign-in"]
                assert (found["state"], found["email"], found["text"]) == (
                    "in", "ana@example.com", WHO + "Now open the app once at home. After that it also works away from home.")
                # Its session ended, so it enters again now, and not in a day.
                await until(lambda: nexus.app.state.phones._known)
                assert (await phone.get("/api/v1/agents")).json == {"refused": "session"}
                phone.challenge = None
                entered = (await phone.enter()).json
                assert entered["relays"] == [relay.address] and entered["computer"] in service.computers
                await until(lambda: nexus.phones()["sign_in"]["connection"] == "connected")
                found = nexus.phones()["sign_in"]
                assert (found["text"], found["works"], found["problem"], found["button"]) == (WHO + "The app also works away from home.", True, False, None)
                assert relay.hellos[-1]["ticket"] == saved(nexus)["ticket"] in service.secrets
                assert relay.hellos[-1]["key"] in {body["key"] for _, body in service.calls if "key" in body}
                assert f"&r=localhost%3A{relay.port}&p=" in nexus.go("POST", "/phones/connect")["qr"]

    run(go())


def test_the_file_and_each_new_sign_in_has_a_new_key(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        sign_in(nexus, service)
        folder = Path(world.deps.config.home_dir) / "phones"
        path, first = folder / "sign-in.json", saved(nexus)
        assert path.stat().st_mode & 0o777 == 0o600 and folder.stat().st_mode & 0o777 == 0o700
        assert [entry.name for entry in folder.iterdir()] == ["sign-in.json"]
        assert set(first) == {"service", "email", "contact", "key", "ticket", "until", "renew", "clock", "relays", "signed_in_at"}
        assert not [word for word in service.secrets if word in path.read_text() and word != first["ticket"]]
        sign_in(nexus, service)
        assert saved(nexus)["key"] != first["key"] and len(service.computers) == 2
    service.calls.clear()
    world.start_again()
    with with_sign_in(world, service) as nexus:  # After a restart, with a ticket that is still good.
        assert nexus.phones()["sign_in"]["text"] == WHO + "Connect a phone, and the app also works away from home."
        assert service.calls == []


PROBLEMS = {
    "not_invited": ("{who} has no access yet. Using the app away from your Wi-Fi is still in beta, and we let more people in step by step. "
                    "If we invited you, sign in with exactly that address.",
                    f" Would you like to take part? Ask for access at {CONTACT}, and we will review your request."),
    "not_confirmed": ("{who} is not confirmed, so it cannot be used here.", f" To ask why, write to {CONTACT}."),
    "too_many": ("This account signed in too often. Try again in a few days.", ""),
    "failed": ("The sign-in did not finish. Try again.", f" No invitation, or password forgotten? Write to {CONTACT}."),
    "no_answer": ("The server does not answer now. Try again later.", ""),
}


ANSWERS = [
    *(("/v1/sign-in", word, word) for word in ("not_invited", "not_confirmed", "too_many")),
    *(("/v1/sign-in", word, "failed") for word in ("denied", "form", "time", "signed_out", 401, 404, b"no json", b"[]", b"[" * 4000, b"{}")),
    *(("/v1/sign-in", word, "no_answer") for word in (429, 500, 503)),
    ("/v1/sign-in", (302, {"Location": "https://localhost:9/x"}), "failed"), ("/v1/sign-in", b'{"a":"' + b"x" * 5000 + b'"}', "failed"),
    ("/oauth2/token", 400, "failed"), ("/oauth2/token", 503, "no_answer"), ("/oauth2/token", b'{"id_token":"a b"}', "failed"),
    ("/oauth2/token", b'{"a":"' + b"x" * 70_000 + b'"}', "failed"),
]


def test_each_refusal_has_its_row(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        for path, answer, row in ANSWERS:
            first, second = PROBLEMS[row]
            for contact in (CONTACT, ""):  # Without it, the sentence with it goes away.
                service.values["/v1/info"], service.answers = {"contact": contact}, {path: answer}
                found = sign_in(nexus, service)
                assert found["text"] == first.format(who="ana@example.com") + (second if contact else "") + LOCAL, (path, answer)
                assert (found["state"], found["problem"]) == ("out", True) and not (Path(world.deps.config.home_dir) / "phones").exists()
        service.answers = {}
        assert sign_in(nexus, service)["state"] == "in"


def test_the_login_page_can_send_the_person_back_with_an_error(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        for given, row in (
                ({"error": "invalid_request", "error_description": "PreSignUp failed with error not invited. "}, "not_invited"),
                ({"error": "server_error", "error_description": "PreSignUp failed with error not invited."}, "not_invited"),
                ({"error": "server_error"}, "no_answer"), ({"error": "access_denied"}, "failed"), ({"error": "<script>"}, "failed"),
                ({"code": ""}, "failed"), ({"error": "x", "error_description": "Call +1 555 0100 now"}, "failed")):
            found, (first, second) = sign_in(nexus, service, **given), PROBLEMS[row]
            assert found["text"] == first.format(who="This e-mail address") + second + LOCAL  # Never a text of the address.
        assert service.names() == []  # And no code is asked.


def test_nobody_is_there_for_the_sign_in(world, service):  # noqa: F811
    with with_sign_in(world, service, mobile_sign_in_address=f"localhost:{free_port()}") as nexus:
        assert nexus.go("POST", "/phones/sign-in") == {"address": None}
        assert nexus.phones()["sign_in"]["text"] == NO_ANSWER


def test_a_service_without_a_certificate_for_its_name_gets_nothing(world, service):  # noqa: F811
    with with_sign_in(world, service, mobile_server_ca="") as nexus:
        assert nexus.go("POST", "/phones/sign-in") == {"address": None}
        assert nexus.phones()["sign_in"]["text"] == NO_ANSWER and service.calls == []


@pytest.mark.parametrize("answer", [None, ..., (..., {"Connection": "close"}), lambda: time.sleep(1.5) or b"{}"])
def test_a_silent_service_holds_nobody(world, service, monkeypatch, answer):  # noqa: F811
    monkeypatch.setattr(phone_sign_in, "_CALL_SECONDS", 0.5)
    with with_sign_in(world, service) as nexus:
        service.answers["/v1/info"], began = answer, time.monotonic()
        waiting = threading.Thread(target=nexus.go, args=("POST", "/phones/sign-in"))
        waiting.start()
        assert nexus.phones()["enabled"]  # Nexus answers meanwhile.
        waiting.join(5)
        assert time.monotonic() - began < 2 and nexus.phones()["sign_in"]["text"] == NO_ANSWER
        asyncio.run(until(lambda: "phone-sign-in" not in {thread.name for thread in threading.enumerate()}))


# -- an answer that nobody may trust ---------------------------------------------------

def adapter(tmp_path, *, local=False, now=time.time, service="tickets.example.com", authority=""):
    return PhoneSignInService(tmp_path, service=service, authority=authority, local=local, now=now)


INFO = {"login": "login.example.com", "client": "abc123", "contact": CONTACT}
HOSTS = ["javascript:alert(1)", "javascript://a.example/%0aalert(1)", "http://login.example.com", "https://login.example.com", "login.example.com/x", "x.localhost",
         "login.example.com?x", "login.example.com#x", "a@login.example.com", "localhost", "127.0.0.1", "192.168.0.1", "10.0.0.1:443", "[::1]", "0x7f.0x1",
         "login.example.com:8443", "login.example.com:443", "Login.example.com", " login.example.com", "login.example.com\n", "a b.example", "login",
         "", None, 5, True, ["login.example.com"], {"a": 1}]


@pytest.mark.parametrize("value", HOSTS)
def test_an_address_of_the_service_is_only_a_name(tmp_path, monkeypatch, value):
    part = adapter(tmp_path)

    async def answer(*given, **more):
        return 200, dict(INFO, login=value)

    monkeypatch.setattr(part, "_ask", answer)
    with pytest.raises(Refused):
        asyncio.run(part.info())
    assert part._relays([value]) is None and part._relays(["relay1.example.com", value]) is None


@pytest.mark.parametrize("change", [{"client": value} for value in ("", "a-b", "a b", "a&x=1", "a" * 129, "é", 5, None)]
                         + [{"contact": value} for value in ("x", "a@b", "a@example.com <x>", "javascript:x@example.com", "a b@example.com", 5, ["a@example.com"], "a" * 250 + "@example.com")])
def test_each_other_value_has_its_form_too(tmp_path, monkeypatch, change):
    part, found = adapter(tmp_path), dict(INFO)

    async def answer(*given, **more):
        return 200, found

    monkeypatch.setattr(part, "_ask", answer)
    assert asyncio.run(part.info()) == Info("login.example.com", "abc123", CONTACT)
    found |= change
    with pytest.raises(Refused):
        asyncio.run(part.info())


TICKET = {"email": "ana@example.com", "ticket": "1893456000.abc", "until": 1893456000, "renew": 1893000000, "now": 1892900000, "relays": ["relay1.example.com"]}


@pytest.mark.parametrize("change", [
    {"email": "x"}, {"email": None}, {"email": "<b>@x.example"}, {"ticket": ""}, {"ticket": "abc"}, {"ticket": "1.a\nb"}, {"ticket": "1." + "a" * 201}, {"ticket": 5},
    {"until": "1"}, {"until": True}, {"until": -1}, {"until": 1.5}, {"until": 10**12}, {"renew": None}, {"now": None}, {"now": "x"},
    {"relays": []}, {"relays": "relay1.example.com"}, {"relays": None}, {"relays": ["relay1.example.com"] * 5}, {"relays": ["http://x.example"]}])
def test_one_wrong_value_refuses_the_whole_ticket(tmp_path, monkeypatch, change):
    part, found = adapter(tmp_path, now=lambda: 1892900100.0), dict(TICKET)

    async def answer(*given, **more):
        return 200, found

    monkeypatch.setattr(part, "_ask", answer)
    key = ComputerKey()
    account = asyncio.run(part.sign_in(key, "a.b.c", None))
    assert (account.relays, account.clock, account.until) == (("relay1.example.com",), -100, 1893456000)
    found |= change
    with pytest.raises(Refused):
        asyncio.run(part.sign_in(key, "a.b.c", None))
    if "email" not in change:
        with pytest.raises(Refused):
            asyncio.run(part.renew(account))


def test_ports_and_localhost_are_only_for_an_address_by_variable_or_flag(tmp_path):
    for name in ("localhost", "localhost:9443", "a.example:8443"):
        assert adapter(tmp_path)._host(name) is None and adapter(tmp_path, local=True)._host(name) == name
    for name in ("127.0.0.1", "http://a.example", "a.example/x"):
        assert adapter(tmp_path, local=True)._host(name) is None
    assert PhoneSignInService.email_of("a.b.c") is None


def test_the_service_learns_the_time_and_a_wrong_clock_is_tried_once_more(tmp_path, service):
    async def go():
        for ahead in (4 * 86400, -4 * 86400, 0):
            service.ahead = ahead
            part = adapter(tmp_path, local=True, service=service.address, authority=str(service.authority))
            info, key = await part.info(), part.new_key()
            path = service.login(part.login_address(info, key=key, state="s" * 9, secret="c" * 9, back="http://localhost:1/phones/signed-in"))
            token = await part.token(info, code=parse_qs(urlsplit(path).query)["code"][0], secret="c" * 9, back="http://localhost:1/phones/signed-in")
            service.calls.clear()
            account = await part.sign_in(key, token, CONTACT)
            assert abs(account.clock - ahead) <= 2 and len(service.calls) == (2 if ahead else 1)
            service.calls.clear()
            changed = await part.renew(account)
            assert len(service.calls) == 1 and changed["ticket"] != account.ticket
        service.answers["/v1/renew"], count = "time", len(service.calls)
        with pytest.raises(Refused) as refused:
            await part.renew(account)
        assert refused.value.word == "time" and len(service.calls) == count + 2  # Not without an end.

    run(go())


# -- the way back from the login page ---------------------------------------------------

def test_only_the_browser_of_this_computer_comes_back(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        path = service.login(nexus.go("POST", "/phones/sign-in")["address"])
        for client, base in ((("192.168.0.9", 5), "http://127.0.0.1:8202"), (("127.0.0.1", 5), "http://192.168.0.5:8202"),
                             (("127.0.0.1", 5), "http://evil.example:8202"), (("127.0.0.1", 5), "http://127.0.0.2:8202"),
                             (("127.0.0.1", 5), "http://localhost.:8202"), (("127.0.0.1", 5), "https://127.0.0.1:8202")):
            there = TestClient(nexus.app, client=client, base_url=base)
            answer = there.get(path, follow_redirects=False)
            assert answer.status_code == 403 and answer.headers["cache-control"] == "no-store" and "code" not in answer.text, base
            assert there.post("/api/v1/phones/sign-in", headers=UI).status_code in (401, 403, 409), base
        assert nexus.here.get(path, headers={"X-Forwarded-For": "1.2.3.4"}, follow_redirects=False).status_code == 403
        assert nexus.here.post(path, follow_redirects=False).status_code in (401, 405)
        assert service.names() == []
        assert come_back(nexus, path)["state"] == "in"  # None of them used it up.


@pytest.mark.parametrize("host", ["127.0.0.1:9000", "localhost:9000", "[::1]:9000", "LOCALHOST:9000", "127.0.0.1"])
def test_through_a_tunnel_the_browser_comes_back_to_its_port(world, service, host):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        here = {"host": host}
        answer = nexus.here.post("/api/v1/phones/sign-in", headers=UI | here)
        address = answer.json()["data"]["address"]
        assert parse_qs(urlsplit(address).query)["redirect_uri"] == [f"http://{host.lower()}/phones/signed-in"]
        answer = nexus.here.get(service.login(address), headers=here | {"Sec-Fetch-Site": "cross-site"}, follow_redirects=False)
        assert answer.status_code == 303 and nexus.phones()["sign_in"]["state"] == "in"


def test_a_call_that_nobody_waits_for(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        assert nexus.go("POST", "/phones/sign-in", status=200)["address"]
        for path in ("/phones/signed-in", "/phones/signed-in?state=x&code=y", "/phones/signed-in?state=%C3%A9", "/phones/signed-in?error=x"):
            assert come_back(nexus, path)["text"] == OUT  # It changes nothing in the one that runs.
        first = service.login(nexus.go("POST", "/phones/sign-in")["address"])
        second = service.login(nexus.go("POST", "/phones/sign-in")["address"])
        assert come_back(nexus, first)["text"] == OUT and service.names() == []  # The newest one counts.
        assert come_back(nexus, second)["state"] == "in"
        assert come_back(nexus, second)["failed"] is None  # The same page again.
        nexus.go("POST", "/phones/sign-out")
        assert come_back(nexus, second)["text"] == FAILED
        assert service.names() == ["/oauth2/token", "/v1/sign-in", "/v1/sign-out"]


def test_the_newest_question_for_the_login_page_counts(world, service):  # noqa: F811
    entered, go_on, asked = threading.Event(), threading.Event(), []

    def info():
        asked.append(1)
        if len(asked) == 1:
            entered.set()
            go_on.wait(10)
        return json.dumps({"login": service.address, "client": "client1"}).encode()

    with with_sign_in(world, service) as nexus:
        service.answers["/v1/info"] = info
        older = threading.Thread(target=nexus.go, args=("POST", "/phones/sign-in"))
        older.start()
        assert entered.wait(10)
        address = nexus.go("POST", "/phones/sign-in")["address"]
        go_on.set()
        older.join(10)
        assert come_back(nexus, service.login(address))["state"] == "in"


def test_a_sign_in_waits_ten_minutes(world, service, monkeypatch):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        path = service.login(nexus.go("POST", "/phones/sign-in")["address"])
        monkeypatch.setattr(phone_account, "SIGN_IN_SECONDS", 0.0)
        assert come_back(nexus, path)["text"] == FAILED and service.names() == []


def test_a_sign_in_that_fails_keeps_the_one_before(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        sign_in(nexus, service)
        before = saved(nexus)
        found = sign_in(nexus, service, error="access_denied")
        assert found["state"] == "in" and found["failed"] == FAILED.removesuffix(LOCAL) and saved(nexus) == before
        assert sign_in(nexus, service)["failed"] is None


@pytest.mark.parametrize("what", ["sign-out", "off"])
def test_a_sign_in_that_comes_too_late_changes_nothing(world, service, what):  # noqa: F811
    entered, go_on = threading.Event(), threading.Event()
    with with_sign_in(world, service) as nexus:
        path = service.login(nexus.go("POST", "/phones/sign-in")["address"])

        def slow():
            entered.set()
            go_on.wait(10)

        # The first answer of the service waits, and then it is a good one.
        service.answers["/v1/sign-in"] = lambda: slow() or json.dumps(
            dict(TICKET, relays=["localhost:9"])).encode()
        back = threading.Thread(target=nexus.here.get, args=(path,), kwargs={"follow_redirects": False})
        back.start()
        assert entered.wait(10)
        if what == "off":
            nexus.set(mobile_app_enabled=False)
        else:
            nexus.go("POST", "/phones/sign-out")
        go_on.set()
        back.join(10)
        if what == "off":
            nexus.set(mobile_app_enabled=True)
        assert nexus.phones()["sign_in"]["state"] == "out" and not (Path(world.deps.config.home_dir) / "phones" / "sign-in.json").exists()


def test_switched_off_in_the_middle_nexus_asks_nobody_any_more(world, service):  # noqa: F811
    entered, go_on = threading.Event(), threading.Event()
    with with_sign_in(world, service) as nexus:
        path = service.login(nexus.go("POST", "/phones/sign-in")["address"])

        def slow():
            entered.set()
            go_on.wait(10)
            return b'{"id_token":"a.b.c"}'

        service.answers["/oauth2/token"] = slow
        back = threading.Thread(target=nexus.here.get, args=(path,), kwargs={"follow_redirects": False})
        back.start()
        assert entered.wait(10)
        nexus.set(mobile_app_enabled=False)
        go_on.set()
        back.join(10)
        assert service.names() == ["/oauth2/token"]


# -- no contact ------------------------------------------------------------------------

def test_without_a_sign_in_nexus_speaks_with_nobody(world, no_network, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(PhoneSignInService, "_ask", lambda *given, **more: asked.append(given))
    with Nexus(world, mobile_sign_in_address="tickets.example.com") as nexus:
        qr = nexus.go("POST", "/phones/connect")["qr"]
        assert "&r=" not in qr and "&p=" not in qr and listeners(nexus.port)
        nexus.go("POST", "/phones/server/retry")
        asyncio.run(asyncio.sleep(0.5))
        assert tasks(nexus) == {"phones-watch"}
    assert no_network == [] and asked == [] and not (Path(world.deps.config.home_dir) / "phones").exists()


def test_signed_in_but_not_necessary_speaks_with_nobody(world, service):  # noqa: F811
    """No phone: neither the relay nor the service, also with a ticket that ended."""
    service.life = 1
    with with_sign_in(world, service) as nexus:
        assert sign_in(nexus, service)["connection"] == "idle"
        service.calls.clear()
        asyncio.run(asyncio.sleep(1.5))
        nexus.go("POST", "/phones/server/retry")
        assert service.calls == [] and tasks(nexus) == {"phones-watch"}
        nexus.set(mobile_app_enabled=False)
        assert tasks(nexus) == set() and nexus.phones()["sign_in"] is None
        nexus.set(mobile_app_enabled=True)
        assert nexus.phones()["sign_in"]["state"] == "in" and service.calls == []


# -- the rows with a relay ----------------------------------------------------------------

def test_each_answer_of_the_relay_has_its_row(world, tmp_path, service, monkeypatch):  # noqa: F811
    monkeypatch.setattr(phone_relay, "_pause", lambda word, last: 600)
    rows = {
        "full": ("The server has no free place now, " + ONLY_HERE, "try_again"),
        "proof": ("The server does not accept this computer now, " + ONLY_HERE, "try_again"),
        "something new": ("The server does not accept this computer now, " + ONLY_HERE, "try_again"),
        "blocked": (f"The server does not accept this computer. The app works only in your local network. To ask why, write to {CONTACT}.", "try_again"),
        "version": ("The server does not work with this version of Nexus, so the app works only in your local network. Update Nexus.", None),
        "replaced": ("Another computer has a copy of this Nexus, and only one of them works away from home. If you do not know that computer, "
                     "sign out and sign in again.", "use_here"),
        "ticket": ("The server does not accept this computer now, " + ONLY_HERE, "try_again"),
    }

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with with_sign_in(world, service, relay) as nexus:
                await nexus.connect()
                sign_in(nexus, service)
                await until(lambda: nexus.phones()["sign_in"]["connection"] == "connected")
                for word, (words, button) in rows.items():
                    relay.answer = {"type": "replaced"} if word == "replaced" else {"type": "refused", "reason": word}
                    relay.say(relay.answer)
                    await until(lambda: nexus.phones()["sign_in"]["problem"])
                    found = nexus.phones()["sign_in"]
                    # A problem wins over "Now open the app once at home".
                    assert (found["text"], found["button"], found["connection"], found["works"]) == (WHO + words, button, "trying", False), word
                    relay.answer = {"type": "ready"}
                    nexus.go("POST", "/phones/server/retry")
                    await until(lambda: nexus.phones()["sign_in"]["connection"] == "connected")
                    assert nexus.phones()["sign_in"]["problem"] is False

                monkeypatch.setattr(phone_relay, "clock_is_wrong", lambda error: True)
                for words in ("The clock of this computer is wrong, so Nexus cannot reach the server. The app works only in your local network.",
                              "The server does not answer now, " + ONLY_HERE):
                    relay.computers[-1].transport.abort()
                    await until(lambda: nexus.phones()["sign_in"]["problem"])
                    found = nexus.phones()["sign_in"]
                    assert (found["text"], found["button"]) == (WHO + words, "try_again")
                    nexus.go("POST", "/phones/server/retry")
                    await until(lambda: nexus.phones()["sign_in"]["connection"] == "connected")
                    monkeypatch.setattr(phone_relay, "clock_is_wrong", lambda error: False)

    run(go())


def test_a_phone_that_was_not_at_home_since_the_sign_in(world, tmp_path, service):  # noqa: F811
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with with_sign_in(world, service, relay) as nexus:
                one, two = await nexus.connect(), await nexus.connect()
                sign_in(nexus, service)
                assert [row["open_at_home"] for row in nexus.phones()["phones"]] == [False, False]  # The text above says it for both.
                await until(lambda: nexus.app.state.phones._known)
                one.challenge = None
                assert (await one.enter()).status == 200
                assert {row["id"]: row["open_at_home"] for row in nexus.phones()["phones"]} == {one.phone_id: False, two.phone_id: True}
                two.challenge = None
                await two.enter()
                assert not any(row["open_at_home"] for row in nexus.phones()["phones"])

    run(go())


def test_the_way_changes_at_once_also_while_nexus_is_busy(world, tmp_path, service):  # noqa: F811
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with with_sign_in(world, service, relay) as nexus:
                phone, switch = await nexus.connect(), nexus.app.state.phones
                tidy = switch.service.tidy

                async def slow():
                    await asyncio.sleep(1)
                    await tidy()

                switch.service.tidy = slow
                path = service.login(nexus.go("POST", "/phones/sign-in")["address"])
                back = asyncio.create_task(asyncio.to_thread(come_back, nexus, path))
                await until(lambda: switch.account.account)
                # Its old session does not count as an entry with the new way.
                assert (await phone.get("/api/v1/agents")).json == {"refused": "session"}
                await back
                await until(lambda: nexus.phones()["sign_in"]["connection"] == "connected")
                assert nexus.phones()["sign_in"]["text"] == WHO + "Now open the app once at home. After that it also works away from home."
                leaving = asyncio.create_task(asyncio.to_thread(nexus.go, "POST", "/phones/sign-out"))
                await until(lambda: switch.account.account is None)
                assert switch.relay.state[0] == "waiting"
                await leaving

    run(go())


def test_the_clock_goes_back_after_the_sign_in(world, tmp_path, service):  # noqa: F811
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with with_sign_in(world, service, relay) as nexus:
                phone = await nexus.connect()
                sign_in(nexus, service)
                account = nexus.app.state.phones.account
                account.account = replace(account.account, signed_in_at="2099-01-01T00:00:00.000000Z")
                phone.challenge = None
                assert (await phone.enter()).status == 200
                await until(lambda: nexus.phones()["sign_in"]["text"] == WHO + "The app also works away from home.")

    run(go())


def test_the_clock_is_behind_at_the_sign_in(world, tmp_path, service):  # noqa: F811
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with with_sign_in(world, service, relay) as nexus:
                phone = await nexus.connect()
                phones = nexus.app.state.phones.service._phones
                phones[phone.phone_id] = replace(phones[phone.phone_id], last_seen_at="2099-01-01T00:00:00.000000Z")
                sign_in(nexus, service)
                await until(lambda: nexus.phones()["sign_in"]["connection"] == "connected")
                assert nexus.phones()["sign_in"]["text"] == WHO + "Now open the app once at home. After that it also works away from home."
                phone.challenge = None
                assert (await phone.enter()).status == 200
                assert nexus.phones()["sign_in"]["text"] == WHO + "The app also works away from home."

    run(go())


def test_the_ticket_of_an_open_line_is_renewed(world, tmp_path, service, monkeypatch):  # noqa: F811
    """Tickets of a few seconds. Each new one is a new line of the computer, and the phone stays."""
    monkeypatch.setattr(phone_account, "_LEAST_SECONDS", 0.2)
    service.life = 7

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with with_sign_in(world, service, relay) as nexus:
                phone = await nexus.connect()
                sign_in(nexus, service)
                await until(lambda: nexus.app.state.phones._known)
                phone.challenge = None
                await phone.enter()
                await until(lambda: len({hello["ticket"] for hello in relay.hellos}) >= 4, 25)
                assert (await phone.get("/api/v1/agents")).status == 200  # Its session did not end.
                tickets = [hello["ticket"] for hello in relay.hellos]
                assert len(tickets) == len(set(tickets)) and len({hello["key"] for hello in relay.hellos}) == 1
                # Other relays are another way: the phone learns them now.
                service.relays = [relay.address, "localhost:9"]
                await until(lambda: nexus.app.state.phones._known[1] == service.relays)
                assert (await phone.get("/api/v1/agents")).json == {"refused": "session"}
                phone.challenge = None
                assert (await phone.enter()).json["relays"] == service.relays

    run(go())


# -- the sign-out ------------------------------------------------------------------------

@pytest.mark.parametrize("dead", [False, True])
def test_sign_out_ends_it_here_at_once(world, tmp_path, service, monkeypatch, dead):  # noqa: F811
    monkeypatch.setattr(phone_sign_in, "_SIGN_OUT_SECONDS", 1.0)

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with with_sign_in(world, service, relay) as nexus:
                sign_in(nexus, service)
                phone = await nexus.connect()
                await until(lambda: nexus.phones()["sign_in"]["connection"] == "connected")
                reader, _ = await relay.call()  # A phone that comes over the relay.
                entered, went_on = threading.Event(), threading.Event()

                def slow():
                    entered.set()
                    went_on.wait(5)
                    return None if dead else b"{}"

                service.answers["/v1/sign-out"], began = slow, time.monotonic()
                asking = asyncio.create_task(asyncio.to_thread(nexus.go, "POST", "/phones/sign-out"))
                assert await asyncio.to_thread(entered.wait, 5)
                # The service did not answer yet, and here it is done.
                assert await asyncio.wait_for(reader.read(), 3) == b""
                assert nexus.app.state.phones.relay.state[0] == "waiting"
                await until(lambda: not (Path(world.deps.config.home_dir) / "phones" / "sign-in.json").exists())
                assert nexus.phones()["sign_in"]["state"] == "out"
                if not dead:
                    went_on.set()
                await asking
                assert time.monotonic() - began < 4
                went_on.set()
                text = f"The server did not answer. If somebody has a copy of this Nexus, write to {CONTACT}." + LOCAL
                assert nexus.phones()["sign_in"]["text"] == (text if dead else OUT)
                phone.challenge = None  # At home it goes on, and forgets the relay.
                assert not {"relays", "computer", "pass"} & set((await phone.enter()).json)
                assert service.names()[-1] == "/v1/sign-out" and len([name for name in service.names() if name == "/v1/sign-out"]) == 1
            world.start_again()
            with with_sign_in(world, service, relay) as nexus:
                assert nexus.phones()["sign_in"]["text"] == OUT

    run(go())


def test_a_copy_of_the_folder_gets_no_ticket_after_a_sign_out(world, tmp_path, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        sign_in(nexus, service)
        (tmp_path / "copy" / "phones").mkdir(parents=True)
        (tmp_path / "copy" / "phones" / "sign-in.json").write_text(json.dumps(saved(nexus)))
        copy = adapter(tmp_path / "copy", local=True, service=service.address, authority=str(service.authority))
        account = copy.load()
        assert asyncio.run(copy.renew(account))["ticket"]
        nexus.go("POST", "/phones/sign-out")
        sign_in(nexus, service)
        with pytest.raises(Refused, match="signed_out"):
            asyncio.run(copy.renew(account))


# -- the file --------------------------------------------------------------------------------

def test_a_reset_of_the_database_does_not_sign_out(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        sign_in(nexus, service)
        before = saved(nexus)
        assert nexus.here.post("/api/v1/admin/reset?keep_agents=false").status_code in (200, 202)
        asyncio.run(until(lambda: nexus.app.state.database_reset_task.done(), 30))
        assert nexus.phones()["sign_in"]["state"] == "in" and saved(nexus) == before


def _account(tmp_path, **changes):
    values = {"email": "ana@example.com", "contact": CONTACT, "key": ComputerKey(), "ticket": "1893456000.abc", "until": 1893456000, "renew": 1893000000,
              "clock": 5, "relays": ("relay1.example.com", "relay2.example.com"), "signed_in_at": "2026-12-31T00:00:00.000000Z"} | changes
    return Account(**values)


def test_the_file_comes_back_and_a_broken_one_is_no_sign_in(tmp_path, caplog):
    part, account = adapter(tmp_path), _account(tmp_path)
    assert part.load() is None and caplog.records == []
    part.save(account)
    again = part.load()
    assert again.key.computer == account.key.computer and {**vars(again), "key": 0} == {**vars(account), "key": 0}
    path = tmp_path / "phones" / "sign-in.json"
    good = json.loads(path.read_text())
    assert adapter(tmp_path, service="other.example.com").load() is None
    for change in ({"email": "x"}, {"contact": "<b>"}, {"key": "abc"}, {"key": 5}, {"key": "!" * 43}, {"ticket": "x"}, {"until": "1"}, {"renew": None}, {"clock": "0"},
                   {"clock": True}, {"relays": []}, {"relays": ["localhost"]}, {"relays": ["javascript:x"]}, {"signed_in_at": 5}):
        path.write_text(json.dumps(good | change))
        assert part.load() is None, change
    for name in good:
        path.write_text(json.dumps({key: value for key, value in good.items() if key != name}))
        assert part.load() is None, name
    for text in ("", "{", "[]", "null", "5", "\x00", "[" * 100_000):
        path.write_text(text)
        assert part.load() is None
    assert good["key"] not in caplog.text and "cannot read" in caplog.text
    part.save_end()
    assert part.load() == "ended" and json.loads(path.read_text()) == {"service": "tickets.example.com", "ended": True}
    part.forget()
    part.forget()
    assert part.load() is None


def test_a_sign_out_also_deletes_what_a_failed_save_left(tmp_path, monkeypatch):
    part, folder = adapter(tmp_path), tmp_path / "phones"

    def full(*given):
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", full)
        with pytest.raises(OSError):
            part.save(_account(tmp_path))
    part.forget()
    assert list(folder.iterdir()) == []


def test_a_broken_file_does_not_stop_nexus(world, service):  # noqa: F811
    folder = Path(world.deps.config.home_dir) / "phones"
    folder.mkdir(parents=True)
    (folder / "sign-in.json").write_text("broken")
    with with_sign_in(world, service) as nexus:
        assert nexus.phones()["sign_in"]["text"] == OUT and nexus.phones()["problem"] is None
        assert sign_in(nexus, service)["state"] == "in"


def test_ended_stays_after_a_restart(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        sign_in(nexus, service)
    (Path(world.deps.config.home_dir) / "phones" / "sign-in.json").write_text(json.dumps({"service": service.address, "ended": True}))
    world.start_again()
    with with_sign_in(world, service) as nexus:
        text = "To use the app away from home again, sign in." + LOCAL
        assert (nexus.phones()["sign_in"]["state"], nexus.phones()["sign_in"]["text"]) == ("ended", text)
        assert sign_in(nexus, service)["state"] == "in"


# -- the renewal, with another clock ------------------------------------------------------------

DAY = 86400.0


class Time:
    def __init__(self):
        self.now = 1_800_000_000.0

    def now_epoch(self):
        return self.now

    def now_iso(self):
        return f"{self.now:020.6f}"


class Rehearsal:
    """The account with a service that answers what the test says, and a clock that the test moves."""

    def __init__(self, **changes):
        self.clock, self.asked, self.saved, self.told = Time(), [], [], 0
        self.answer = lambda: self.ticket()
        now = self.clock.now
        self.account = PhoneAccount(self, clock=self.clock, on_change=self._told)
        self.account.account = Account(**{
            "email": "ana@example.com", "contact": CONTACT, "key": ComputerKey(), "ticket": "1.a", "until": int(now + 7 * DAY), "renew": int(now + 3 * DAY),
            "clock": 0, "relays": ("relay1.example.com",), "signed_in_at": "x"} | changes)

    def _told(self):
        self.told += 1

    def ticket(self, *, ahead=0, **more):
        now = self.clock.now + ahead
        return {"ticket": f"{len(self.asked)}.t", "until": int(now + 7 * DAY), "renew": int(now + 3 * DAY), "clock": ahead,
                "relays": ("relay1.example.com",)} | more

    async def renew(self, account):
        self.asked.append(self.clock.now)
        found = self.answer()
        if isinstance(found, Exception):
            raise found
        return found

    def save(self, account):
        self.saved.append(account.ticket)

    def save_end(self):
        self.saved.append("ended")

    async def later(self, seconds):
        """The look of every 30 seconds wakes the account."""
        self.clock.now += seconds
        count = len(self.asked)
        self.account.need(True)
        await asyncio.sleep(0.02)
        return len(self.asked) - count


def rehearse(work, **changes):
    async def go():
        here = Rehearsal(**changes)
        here.account.need(True)
        await asyncio.sleep(0.02)
        await work(here)
        here.account.need(False)

    run(go())


def test_a_new_ticket_comes_after_three_days_and_not_before():
    async def go(here):
        assert here.asked == [] and await here.later(3 * DAY - 10) == 0
        assert await here.later(11) == 1 and here.account.account.ticket == "1.t" and here.saved == ["1.t"] and here.told == 1
        assert await here.later(60) == 0 and await here.later(3 * DAY) == 1

    rehearse(go)


def test_without_an_answer_the_pauses_grow_to_an_hour():
    async def go(here):
        here.answer = lambda: NoAnswer()
        assert await here.later(3 * DAY + 1) == 1
        for pause in (60, 120, 240, 480, 960, 1920, 3600, 3600):
            assert await here.later(pause * 0.89) == 0 and await here.later(pause * 0.12) == 1, pause
        assert here.account.ready() and here.account.account.ticket == "1.a"
        here.answer = here.ticket
        here.account.try_again()  # The person does not wait.
        await asyncio.sleep(0.02)
        assert here.account.account.ticket != "1.a" and await here.later(60) == 0

    rehearse(go)


@pytest.mark.parametrize("word", ["time", "form", "denied", "wrong"])
def test_these_refusals_count_as_no_answer(word):
    async def go(here):
        here.answer = lambda: Refused(word, 500 if word == "time" else None)
        assert await here.later(3 * DAY + 1) == 1 and await here.later(30) == 0 and await here.later(31) == 1
        assert here.account.account.ticket == "1.a" and here.account.account.clock == (500 if word == "time" else 0)
        assert await here.later(5 * DAY) == 1 and here.account.account is not None  # Also when the ticket ends.

    rehearse(go)


def test_signed_out_counts_only_when_the_ticket_ends():
    async def go(here):
        here.answer = lambda: Refused("signed_out", 0)
        assert await here.later(3 * DAY + 1) == 1 and here.account.account.ticket == "1.a"
        found = here.account.describe(phones=1, entered=1, relay=("connected", ""), wrong_clock=False)
        assert found["text"] == WHO + "The app also works away from home."  # Nobody notices it.
        for _ in range(3):
            assert await here.later(DAY - 10) == 0 and await here.later(11) == 1
        here.answer = here.ticket  # A mistake that somebody repaired.
        assert await here.later(DAY + 1) == 1 and here.account.account.ticket == "5.t"
        here.answer = lambda: Refused("signed_out", 0)
        await here.later(3 * DAY + 1)
        for _ in range(5):
            await here.later(DAY)
        assert here.account.account is None and here.saved[-1] == "ended"
        found = here.account.describe(phones=1, entered=0, relay=("waiting", ""), wrong_clock=False)
        assert (found["state"], found["text"]) == ("ended", "To use the app away from home again, sign in." + LOCAL)
        asked = len(here.asked)
        assert await here.later(10 * DAY) == 0 and len(here.asked) == asked

    rehearse(go)


def test_an_old_ticket_asks_the_service_before_the_relay():
    async def go(here):
        now = here.clock.now
        here.account.need(False)
        here.clock.now = now + 10 * DAY  # Ten days without internet.
        assert not here.account.ready()
        here.answer = lambda: NoAnswer()
        assert await here.later(0) == 1
        assert here.account.ready()  # This computer can be on the guest list, so the relay may see the old ticket.
        here.answer = here.ticket
        assert await here.later(70) == 1 and here.account.account.until > here.clock.now and here.account.ready()

    rehearse(go)


@pytest.mark.parametrize("ahead", [4 * DAY, -4 * DAY, 200 * DAY, -200 * DAY])
def test_a_wrong_clock_renews_neither_always_nor_too_late(ahead):
    async def go(here):
        here.answer = lambda: here.ticket(ahead=int(ahead))
        here.account.refused()
        await asyncio.sleep(0.02)
        assert len(here.asked) == 1 and here.account.account.clock == ahead
        for _ in range(5):
            assert await here.later(DAY / 2) == 0
        assert await here.later(DAY / 2 + 40) == 1

    rehearse(go)


def test_the_relay_makes_nexus_ask_at_most_once_in_fifteen_minutes():
    async def go(here):
        for _ in range(5):
            here.account.refused()
            await asyncio.sleep(0.01)
        assert len(here.asked) == 1
        found = here.account.describe(phones=1, entered=1, relay=("unknown", "ticket"), wrong_clock=False)
        assert found["text"] == WHO + "The server does not accept this computer now, " + ONLY_HERE
        here.clock.now += 899
        here.account.refused()
        await asyncio.sleep(0.01)
        assert len(here.asked) == 1
        here.clock.now += 2
        here.answer = lambda: NoAnswer()
        here.account.refused()
        assert here.account.describe(phones=1, entered=1, relay=("unknown", "ticket"), wrong_clock=False)["text"] == WHO + "Connecting to the server…"
        await asyncio.sleep(0.01)
        assert len(here.asked) == 2
        found = here.account.describe(phones=1, entered=1, relay=("unknown", "ticket"), wrong_clock=False)
        assert found["text"] == WHO + "The server does not answer now, " + ONLY_HERE and found["button"] == "try_again"

    rehearse(go)


def test_a_service_that_always_says_now_does_not_keep_nexus_busy():
    async def go(here):
        here.answer = lambda: here.ticket(until=int(here.clock.now) - 5, renew=int(here.clock.now) - 9)
        assert await here.later(3 * DAY + 1) == 1 and await here.later(20) == 0 and await here.later(11) == 1

    rehearse(go)


def test_nobody_asks_while_no_phone_needs_it():
    async def go(here):
        here.account.need(False)
        here.clock.now += 30 * DAY
        here.account.refused()
        here.account.try_again()
        await asyncio.sleep(0.02)
        assert here.asked == [] and await here.later(0) == 1

    rehearse(go)


def test_an_error_of_our_own_does_not_end_the_renewal(caplog):
    async def go(here):
        here.answer = lambda: ValueError("x")
        assert await here.later(3 * DAY + 1) == 1 and await here.later(70) == 1 and here.account.account is not None

    rehearse(go)
    assert "could not ask for a new ticket" in caplog.text


# -- nothing secret leaves --------------------------------------------------------------------------

def test_no_log_has_a_secret(world, tmp_path, service, capfd):  # noqa: F811
    """With the web server of Nexus and everything that it can write."""
    import httpx

    with_sign_in(world, service)  # Only for its settings.
    world.deps.config.mobile_app_enabled = True
    root, quiet = logging.getLogger(), [logging.getLogger(name) for name in ("httpx", "httpcore")]
    handler, before = logging.FileHandler(tmp_path / "root.log"), root.level
    root.addHandler(handler)
    root.setLevel(1)
    for logger in quiet:  # The client of this test writes its addresses too.
        logger.setLevel(100)
    try:
        with served(world.deps, log_level="trace") as address, httpx.Client(base_url=address, headers=UI) as here:
            def login(**more):
                found = here.post("/api/v1/phones/sign-in").json()["data"]["address"]
                service.secrets |= {parse_qs(urlsplit(found).query)[name][0] for name in ("nonce", "code_challenge")}
                return here.get(service.login(found, **more)).status_code

            assert [login(), login(), login(error="x", error_description="a-text-of-the-address")] == [303] * 3
            for path in ("/phones/signed-in", "/phones/signed-in/"):
                here.get(f"{path}?code=a-used-code&state=x")
            account = json.loads((Path(world.deps.config.home_dir) / "phones" / "sign-in.json").read_text())
            assert here.post("/api/v1/phones/sign-out").status_code == 200
            service.answers["/v1/sign-in"] = b"{}"
            assert login() == 303
    finally:
        root.setLevel(before)
        root.removeHandler(handler)
        handler.close()
        for logger in quiet:
            logger.setLevel(0)
    written = "".join(capfd.readouterr()) + (tmp_path / "root.log").read_text()
    assert "/phones/signed-in HTTP" in written and "Started scope=" in written  # It writes the path, and it did write everything.
    for secret in {*service.secrets, account["key"], account["ticket"], "ana@example.com", "a-used-code", "a-text-of-the-address"}:
        assert secret not in written


def test_no_other_page_shows_nexus_in_a_frame(world):  # noqa: F811
    with world.client() as here:
        assert here.get("/").headers["content-security-policy"] == "frame-ancestors 'none'"


def test_the_dashboard_shows_no_address_of_the_service(world, service):  # noqa: F811
    with with_sign_in(world, service) as nexus:
        assert service.address not in json.dumps([nexus.phones(), nexus.go("GET", "/settings"), nexus.go("GET", "/info")])
