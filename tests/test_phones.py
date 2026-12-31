"""The phones of the person without a network: QR code, binding, entry, sessions, passes and removal."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

pytest.importorskip("cryptography")
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from nexus_connector_core.console.pairing import digest
from phone_client import PhoneClient

from okto_nexus.adapters.inbound.phones.keys import clean_key, proof_is_right
from okto_nexus.adapters.outbound.sqlite.phones import SqlitePhoneRepository
from okto_nexus.application.phones import PhoneRefused, PhoneService, phone_code
from okto_nexus.domain.phones import app_is_new_enough, clean_name, is_fresh, qr_text
from okto_nexus.errors import OktoNexusError

FINGERPRINT = "86ad9afb262bca8c5658105977d9035fd7371a429ea73c36f756e84770dc4356"
DAY = 24 * 3600


class World:
    """Nexus. ``again`` is a restart."""

    def __init__(self, factory, clock):
        self.factory, self.clock, self.relays = factory, clock, None
        self.ended, self.changes = [], 0
        self.again()

    def again(self):
        self.service = PhoneService(
            factory=self.factory, repository=SqlitePhoneRepository(), clock=self.clock, fingerprint=FINGERPRINT, name="Desk", version="0.7.0",
            clean_key=clean_key, proof_is_right=proof_is_right, addresses=lambda: ["192.168.0.5:8211"], server=lambda: self.relays)
        self.service.on_end = self.ended.append
        self.service.on_change = self._changed
        asyncio.run(self.service.load())

    def _changed(self):
        self.changes += 1

    def pass_time(self, seconds):
        self.clock.tick(seconds)
        asyncio.run(self.service.tidy())

    def rows(self, columns="phone_id, removed_at IS NOT NULL"):
        with self.factory.unit_of_work(write=False) as uow:
            return [tuple(row) for row in uow.connection.execute(f"SELECT {columns} FROM phones ORDER BY created_at, phone_id")]

    def waiting(self, phone=None):
        """A phone that shows its code."""
        phone = phone or PhoneClient(self.service.invite())
        given = self.service.pair(phone.pair_body())
        phone.binding = given["id"]
        assert self.service.number({"id": phone.binding, "number": phone.number}) == {"wait": "Desk"}
        phone.code = phone_code(fingerprint=FINGERPRINT, key=phone.key, phone=phone.number, nexus=given["number"])
        return phone

    def allowed(self):
        phone = self.waiting()
        phone.phone_id = asyncio.run(self.service.allow(phone.binding))
        return phone

    def enter(self, phone, **changes):
        challenge = self.service.challenge({"phone": phone.phone_id})["challenge"]
        body = {"phone": phone.phone_id, "challenge": challenge, "proof": phone.proof(challenge), "app": "0.1.0"} | changes
        return asyncio.run(self.service.enter(body))

    def connected(self):
        phone = self.allowed()
        phone.session = self.enter(phone)["session"]
        return phone

    def session(self, phone):
        return self.service.session(phone.session)


@pytest.fixture
def nexus(migrated_factory, fake_clock):
    return World(migrated_factory, fake_clock)


def refusal(work):
    with pytest.raises(PhoneRefused) as refused:
        result = work()
        if hasattr(result, "__await__"):
            asyncio.run(_finish(result))
    return refused.value.status, refused.value.word


async def _finish(work):
    return await work


# -- values of the contract ------------------------------------------------------

def test_the_values_of_the_contract(monkeypatch):
    """Copied from ``phone-port-vectors.json`` of okto-nexus-mobile."""
    for parts, value in (("a", "bc"), "b534ce16ac9c8b36823f39a395ce8e0e3c7ad9605b82b5444f18cadacd217a5d"), \
            (("ab", "c"), "f2939f903016e5bb29b1e4a61cdbd376220ca03a24180b39995f2d50f2e0a647"), \
            (("", "ç€"), "ce23012a63a328580c8fb57d80768fc54a61a1eea6ac8602ba990bd7108305aa"):
        assert digest(*parts) == value
    phone, nexus = "RVadpX9Le_Ry16hk70eBRRyuY4P-6fsK5AxZqhzkdbc", "9c_LVwt-2sLtFuGgJdUBVdYUjec5f0BoeQzfwUIwAHA"
    assert digest(phone) == "2e6700860e7f176eef6d24fc1257b993ed51dcf2864bbdd4c9f52f8a6ecac88f"
    assert phone_code(fingerprint=FINGERPRINT, key="dGVzdCBrZXksIG5vdCBhIHJlYWwgb25l", phone=phone, nexus=nexus) == "NA6-P8L"
    assert digest("okto-nexus phone 1", FINGERPRINT, "0123456789abcdef", nexus) == \
        "cf78aa31ab82116e7013673b8698c793ddf92400157fdfc9fced0f858c2639c0"
    assert qr_text(fingerprint="hq2a-yYryoxWWBBZd9kDX9c3GkKepzw291boR3DcQ1Y", secret=phone, name="João's Mac",
                   addresses=["192.168.0.146:8211", "[fd00::1]:8211"], computer="m3dzx6qzbbxcgkdjrozwdszhh4",
                   relays=["relay1.example.com"], relay_pass="EtjDbmrJkKLo-rdI-UAKRrDZgo43XqkybAiFDJGejk4") == (
        "okto-nexus-phone:1?f=hq2a-yYryoxWWBBZd9kDX9c3GkKepzw291boR3DcQ1Y&s=RVadpX9Le_Ry16hk70eBRRyuY4P-6fsK5AxZqhzkdbc"
        "&n=Jo%C3%A3o%27s%20Mac&a=192.168.0.146%3A8211&a=%5Bfd00%3A%3A1%5D%3A8211&c=m3dzx6qzbbxcgkdjrozwdszhh4"
        "&r=relay1.example.com&p=EtjDbmrJkKLo-rdI-UAKRrDZgo43XqkybAiFDJGejk4")


def test_versions_names_and_times():
    for version in ("0.1.0", "0.1", "0.2.0-beta", "1", "10.0.0+7"):
        assert app_is_new_enough(version), version
    for version in (None, 1, "", "0.0.9", "new", "v1.0.0", "1234567", "٣.0.0"):
        assert not app_is_new_enough(version), version
    assert clean_name("  Ana\n\u202e\x00 phone ", "Phone") == "Ana phone" and clean_name("\n\x07", "Phone") == "Phone"
    assert len(clean_name("x" * 5000, "Phone")) == 60
    assert is_fresh(1_000_000, now=1000) and is_fresh(970_000, now=1000) and is_fresh(1_030_000, now=1000)
    for time in (969_999, 1_030_001, "1000000", 1_000_000.0, True, None):
        assert not is_fresh(time, now=1000), time


def test_a_key_has_one_text_and_only_p256_counts():
    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    points = [key.public_bytes(serialization.Encoding.X962, form) for form in (
        serialization.PublicFormat.UncompressedPoint, serialization.PublicFormat.CompressedPoint)]
    head = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")
    short = bytes.fromhex("3039301306072a8648ce3d020106082a8648ce3d030107032200")
    texts = [base64.urlsafe_b64encode(data).decode() for data in (head + points[0], short + points[1])]
    assert clean_key(texts[0]) == clean_key(texts[1]) == clean_key(texts[0].rstrip("=")) is not None
    other = ec.generate_private_key(ec.SECP384R1()).public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    for bad in ("", "a", "%%%", "ä", base64.urlsafe_b64encode(other).decode(), texts[0][:-8]):
        assert clean_key(bad) is None, bad
        assert not proof_is_right(texts[0], bad, b"x")


# -- binding -----------------------------------------------------------------------

def test_the_person_compares_the_code_and_allows_the_phone(nexus):
    assert not nexus.service.wanted() and nexus.service.passes() == []
    phone = PhoneClient(nexus.service.invite())
    assert phone.qr["a"] == ["192.168.0.5:8211"] and not {"c", "r", "p"} & set(phone.qr)
    assert nexus.service.wanted() and nexus.service.describe()["expects_seconds"] == 600 and nexus.service.describe()["pending"] is None
    nexus.waiting(phone)
    pending = nexus.service.describe()["pending"]
    assert pending == {"id": phone.binding, "name": "Ana's phone", "model": "Pixel 9", "code": phone.code}
    assert nexus.rows() == []
    phone.phone_id = asyncio.run(nexus.service.allow(phone.binding))
    assert nexus.rows() == [(phone.phone_id, 0)] and nexus.service.describe()["pending"] is None
    for _ in range(2):  # A lost answer.
        assert asyncio.run(_finish(nexus.service.wait({"id": phone.binding}))) == {"state": "allowed", "phone": phone.phone_id}
    entered = nexus.enter(phone)
    assert {name: entered[name] for name in ("protocol", "nexus", "addresses", "now")} == {
        "protocol": 1, "nexus": "0.7.0", "addresses": ["192.168.0.5:8211"], "now": int(nexus.clock.now_epoch() * 1000)}
    assert not {"relays", "computer", "pass"} & set(entered)
    assert refusal(lambda: nexus.service.wait({"id": phone.binding})) == (403, "closed")


def test_lost_answers_of_the_first_steps(nexus):
    phone = PhoneClient(nexus.service.invite())
    first = nexus.service.pair(phone.pair_body())
    assert nexus.service.pair(phone.pair_body()) == first
    assert refusal(lambda: nexus.service.pair(phone.pair_body(name="Another"))) == (403, "closed")
    body = {"id": first["id"], "number": phone.number}
    assert nexus.service.number(body) == nexus.service.number(body) == {"wait": "Desk"}
    code = nexus.service.describe()["pending"]["code"]
    assert refusal(lambda: nexus.service.number(body | {"number": "another"})) == (403, "denied")
    assert nexus.service.describe()["pending"]["code"] == code
    assert refusal(lambda: nexus.service.pair(phone.pair_body())) == (403, "closed")  # The next step came.

    async def wait_and_refuse():
        waiting = asyncio.create_task(_finish(nexus.service.wait({"id": first["id"]})))
        await asyncio.sleep(0.01)
        with pytest.raises(PhoneRefused):
            nexus.service.number(body)
        nexus.service.refuse(first["id"])
        return await waiting

    assert asyncio.run(wait_and_refuse()) == {"state": "refused"}
    assert asyncio.run(_finish(nexus.service.wait({"id": first["id"]}))) == {"state": "refused"} and nexus.rows() == []


def test_a_wrong_promise_ends_the_binding(nexus):
    phone = PhoneClient(nexus.service.invite())
    binding = nexus.service.pair(phone.pair_body())["id"]
    assert refusal(lambda: nexus.service.number({"id": binding, "number": "wrong"})) == (403, "denied")
    assert nexus.service.describe()["pending"] is None
    assert refusal(lambda: nexus.service.number({"id": binding, "number": phone.number})) == (403, "closed")
    assert refusal(lambda: nexus.service.pair(phone.pair_body())) == (403, "closed")


def test_the_qr_code_works_once_and_for_ten_minutes(nexus):
    phone = PhoneClient(nexus.service.invite())
    assert refusal(lambda: nexus.service.pair(phone.pair_body(secret="x" * 43))) == (403, "closed")
    for changes in ({"app": "0.0.1"}, {"app": None}):  # It does not use up the secret.
        assert refusal(lambda changes=changes: nexus.service.pair(phone.pair_body(**changes))) == (403, "version")
    for changes in ({"key": "x"}, {"promise": "x"}, {"promise": "A" * 64}):
        assert refusal(lambda changes=changes: nexus.service.pair(phone.pair_body(**changes))) == (403, "denied")
    for changes in ({"name": 3}, {"model": None}, {"secret": ["x"]}):
        assert refusal(lambda changes=changes: nexus.service.pair(phone.pair_body(**changes))) == (403, "denied")
    nexus.clock.tick(601)
    assert refusal(lambda: nexus.service.pair(phone.pair_body())) == (403, "closed")
    assert not nexus.service.wanted()
    nexus.pass_time(0)
    assert nexus.service.passes() == []


def test_a_new_qr_code_ends_the_older_one_and_the_phone_that_waits(nexus):
    old = PhoneClient(nexus.service.invite())
    waiting = nexus.waiting()
    assert refusal(lambda: nexus.service.pair(old.pair_body())) == (403, "closed")

    async def new():
        decision = asyncio.create_task(_finish(nexus.service.wait({"id": waiting.binding})))
        await asyncio.sleep(0.01)
        nexus.service.invite()
        with pytest.raises(PhoneRefused) as refused:
            await decision
        return refused.value.word

    assert asyncio.run(new()) == "closed"
    with pytest.raises(OktoNexusError):
        asyncio.run(nexus.service.allow(waiting.binding))
    allowed = nexus.allowed()  # A phone that the person allowed can still enter after a new QR code.
    nexus.service.invite()
    assert nexus.enter(allowed)["session"]


def test_a_phone_that_never_entered_is_gone_with_its_binding(nexus):
    phone = nexus.allowed()
    nexus.pass_time(599)
    assert nexus.rows() == [(phone.phone_id, 0)]
    nexus.pass_time(2)
    assert nexus.rows() == [] and refusal(lambda: nexus.enter(phone)) == (401, "removed")
    phone = nexus.allowed()
    nexus.again()
    nexus.pass_time(0)
    assert nexus.rows() == []


def test_twenty_phones(nexus):
    phones = [nexus.connected() for _ in range(20)]
    with pytest.raises(OktoNexusError, match="20 phones"):
        nexus.service.invite()
    asyncio.run(nexus.service.remove(phones[3].phone_id))
    waiting = nexus.waiting()
    nexus.pass_time(31)
    assert len(nexus.service.passes()) == 21
    asyncio.run(nexus.service.allow(waiting.binding))
    assert len(nexus.service.describe()["phones"]) == 20


# -- entry -------------------------------------------------------------------------

def test_a_challenge_works_once_and_for_thirty_seconds(nexus):
    phone, other = nexus.connected(), nexus.connected()

    def enter(challenge, **changes):
        body = {"phone": phone.phone_id, "challenge": challenge, "proof": phone.proof(challenge), "app": "0.1.0"}
        return asyncio.run(nexus.service.enter(body | changes))

    def ask(who=phone):
        return nexus.service.challenge({"phone": who.phone_id})["challenge"]

    challenge = ask()
    assert enter(challenge)["session"] and refusal(lambda: enter(challenge)) == (403, "denied")
    assert refusal(lambda: enter(ask(other))) == (403, "denied")
    assert refusal(lambda: enter("")) == refusal(lambda: enter("made up")) == (403, "denied")
    challenge = ask()
    nexus.clock.tick(31)
    assert refusal(lambda: enter(challenge)) == (403, "denied")
    challenge = ask()
    assert refusal(lambda: enter(challenge, proof=other.proof(challenge, phone=phone.phone_id))) == (403, "denied")
    assert refusal(lambda: enter(challenge)) == (403, "denied")  # A wrong proof uses it up.
    assert refusal(lambda: enter(ask(), app="0.0.1")) == (403, "version")
    first = ask()
    for _ in range(4):
        ask()
    assert refusal(lambda: enter(first)) == (403, "denied")  # At most four.


def test_the_challenge_for_the_next_entry(nexus):
    phone = nexus.allowed()

    def enter(challenge):
        return asyncio.run(nexus.service.enter({"phone": phone.phone_id, "challenge": challenge, "proof": phone.proof(challenge), "app": "0.1.0"}))

    first = nexus.enter(phone)["challenge"]
    nexus.pass_time(DAY - 1)
    second = enter(first)["challenge"]
    assert refusal(lambda: enter(first)) == (403, "denied")
    nexus.enter(phone)
    assert refusal(lambda: enter(second)) == (403, "denied")  # Only the newest one.
    third = nexus.enter(phone)["challenge"]
    nexus.pass_time(DAY)
    assert refusal(lambda: enter(third)) == (403, "denied")
    fourth = nexus.enter(phone)["challenge"]
    nexus.again()
    assert refusal(lambda: enter(fourth)) == (403, "denied")


def test_sessions_end(nexus):
    phone = nexus.connected()
    sessions = [phone.session, *(nexus.enter(phone)["session"] for _ in range(4))]
    assert [nexus.service.session(token) is not None for token in sessions] == [False, True, True, True, True]
    assert len(nexus.ended) == 1 and nexus.ended[0].ended
    nexus.pass_time(DAY - 1)
    assert nexus.service.session(sessions[-1])
    nexus.pass_time(2)
    assert nexus.service.session(sessions[-1]) is None and len(nexus.ended) == 5
    token = nexus.enter(phone)["session"]
    nexus.clock.tick(-30)
    assert nexus.service.session(token)  # A clock that corrects itself.
    nexus.clock.tick(-3600)
    assert nexus.service.session(token) is None
    nexus.again()
    assert nexus.service.session(sessions[0]) is None and nexus.service.session("") is None


def test_the_last_contact_is_on_the_disk_only_sometimes(nexus):
    phone = nexus.connected()
    first = nexus.rows("last_seen_at")
    assert first != [(None,)]  # At once, or a restart would delete the phone.
    nexus.clock.set_iso("2026-06-07T00:01:00.000000Z")
    assert nexus.session(phone)
    nexus.pass_time(60)
    assert nexus.rows("last_seen_at") == first
    assert nexus.service.describe()["phones"][0]["last_seen_at"] == "2026-06-07T00:01:00.000000Z"
    nexus.pass_time(300)
    assert nexus.rows("last_seen_at") == [("2026-06-07T00:01:00.000000Z",)]
    nexus.clock.set_iso("2026-06-07T00:02:00.000000Z")
    assert nexus.session(phone)
    asyncio.run(nexus.service.close())
    assert nexus.rows("last_seen_at") == [("2026-06-07T00:02:00.000000Z",)]


# -- removal -----------------------------------------------------------------------

def test_only_the_phone_itself_ends_the_wait_after_a_removal(nexus):
    phone, other = nexus.connected(), nexus.connected()
    nexus.pass_time(31)
    session = nexus.session(phone)
    asyncio.run(nexus.service.remove(phone.phone_id))
    assert session.ended and nexus.session(phone) is None and not nexus.session(other).ended
    assert [row["id"] for row in nexus.service.describe()["phones"]] == [other.phone_id]
    assert (phone.phone_id, 1) in nexus.rows()
    assert refusal(lambda: nexus.enter(phone, proof=other.proof("x"))) == (401, "removed")
    assert (phone.phone_id, 1) in nexus.rows() and len(nexus.service.passes()) == 2
    nexus.again()
    assert refusal(lambda: nexus.enter(phone)) == (401, "removed")
    assert nexus.rows() == [(other.phone_id, 0)]
    nexus.pass_time(29)  # Its last answer can still be on the way.
    assert len(nexus.service.passes()) == 2
    nexus.pass_time(2)
    assert len(nexus.service.passes()) == 1


def test_the_last_phone_too_can_learn_for_seven_days(nexus):
    phone = nexus.connected()
    asyncio.run(nexus.service.remove(phone.phone_id))
    nexus.pass_time(7 * DAY - 60)
    assert nexus.service.wanted() and nexus.service.passes()
    nexus.pass_time(61)
    assert nexus.rows() == []
    nexus.pass_time(31)
    assert not nexus.service.wanted() and nexus.service.passes() == []


def test_the_same_phone_comes_back(nexus):
    phone = nexus.connected()
    asyncio.run(nexus.service.rename(phone.phone_id, " Blue\nphone "))
    before = nexus.rows("phone_id, relay_pass, name")

    def again():
        phone.qr = PhoneClient(nexus.service.invite()).qr
        nexus.waiting(phone)
        return asyncio.run(nexus.service.allow(phone.binding))

    session = nexus.session(phone)
    assert again() == phone.phone_id and session.ended
    [(phone_id, relay_pass, name)] = nexus.rows("phone_id, relay_pass, name")
    assert (phone_id, name) == (phone.phone_id, "Blue phone") and relay_pass != before[0][1]
    phone.session = nexus.enter(phone)["session"]
    asyncio.run(nexus.service.remove(phone.phone_id))
    assert again() == phone.phone_id and nexus.rows() == [(phone.phone_id, 0)]
    assert nexus.enter(phone)["session"]


def test_forget_and_forget_all(nexus):
    phone, other = nexus.connected(), nexus.connected()
    session = nexus.session(phone)
    assert asyncio.run(nexus.service.forget(session)) == {"forgotten": True}
    assert nexus.rows() == [(other.phone_id, 0)] and nexus.session(phone) is None
    nexus.service.end_phone(phone.phone_id)
    assert session.ended
    assert refusal(lambda: nexus.enter(phone)) == (401, "removed")
    session = nexus.session(other)
    with nexus.factory.unit_of_work() as uow:
        uow.connection.execute("DELETE FROM phones")
    asyncio.run(nexus.service.forget_all())
    assert session.ended and not nexus.service.wanted() and nexus.service.passes() == []


def test_a_failed_write_changes_nothing(nexus, monkeypatch):
    phone, waiting = nexus.connected(), nexus.waiting()

    def fails(change):
        raise OktoNexusError("DB_ERROR", "locked", {})

    monkeypatch.setattr(nexus.service, "_write", fails)
    for work in (lambda: nexus.service.remove(phone.phone_id), lambda: nexus.service.rename(phone.phone_id, "x"),
                 lambda: nexus.service.allow(waiting.binding), lambda: nexus.service.forget(nexus.session(phone))):
        with pytest.raises(OktoNexusError):
            asyncio.run(work())
    assert nexus.session(phone) and nexus.service.describe()["pending"] and len(nexus.service.describe()["phones"]) == 1
    assert nexus.enter(phone)["session"]


def test_a_change_that_runs_while_the_app_goes_off(nexus):
    """The disk can need a moment, and the person can switch the app off in it."""
    phone = nexus.connected()
    given, free = nexus.service._write, asyncio.Event()

    async def slow(change):
        await free.wait()
        await given(change)

    async def go():
        nexus.service._write = slow
        rename = asyncio.create_task(nexus.service.rename(phone.phone_id, "Kitchen"))
        await asyncio.sleep(0)
        close = asyncio.create_task(nexus.service.close())
        await asyncio.sleep(0)
        free.set()
        await asyncio.gather(rename, close)
        await nexus.service.load()

    asyncio.run(go())
    assert [phone["name"] for phone in nexus.service.describe()["phones"]] == ["Kitchen"]


def test_a_phone_that_entered_is_not_lost_when_the_disk_was_busy(nexus, monkeypatch):
    phone = nexus.allowed()

    def fails(change):
        raise OktoNexusError("DB_ERROR", "locked", {})

    with monkeypatch.context() as patch:
        patch.setattr(nexus.service, "_write", fails)
        phone.session = nexus.enter(phone)["session"]
    nexus.pass_time(1)
    nexus.again()  # Nexus was killed, so nothing saved it at the end.
    nexus.pass_time(1)
    assert nexus.enter(phone)["session"]


# -- passes and the server -----------------------------------------------------------

def test_the_pass_of_the_qr_code_works_until_the_first_entry(nexus):
    nexus.relays = ("m3dzx6qzbbxcgkdjrozwdszhh4", ["relay1.example.com"])
    phone = PhoneClient(nexus.service.invite())
    assert phone.qr["c"] == ["m3dzx6qzbbxcgkdjrozwdszhh4"] and phone.qr["r"] == ["relay1.example.com"]
    first = digest(phone.relay_pass)
    assert nexus.service.passes() == [first]
    nexus.waiting(phone)
    phone.phone_id = asyncio.run(nexus.service.allow(phone.binding))
    allowed = asyncio.run(_finish(nexus.service.wait({"id": phone.binding})))
    assert allowed["relays"] == ["relay1.example.com"] and allowed["computer"] == nexus.relays[0]
    assert nexus.service.passes() == [digest(allowed["pass"]), first]
    entered = nexus.enter(phone)
    assert entered["pass"] == allowed["pass"] and entered["relays"] == ["relay1.example.com"]
    nexus.pass_time(29)
    assert first in nexus.service.passes()
    nexus.pass_time(2)
    assert nexus.service.passes() == [digest(allowed["pass"])]
    nexus.relays = ("m3dzx6qzbbxcgkdjrozwdszhh4", ["other.example.com"])
    assert nexus.enter(phone)["relays"] == ["other.example.com"]
    nexus.relays = None
    assert "relays" not in nexus.enter(phone)


def test_at_most_32_passes_and_the_phones_in_use_first(nexus):
    removed = [nexus.connected() for _ in range(20)]
    for phone in removed:
        nexus.clock.tick(1)
        asyncio.run(nexus.service.remove(phone.phone_id))
    living = [nexus.connected() for _ in range(18)]
    nexus.pass_time(31)
    waiting = PhoneClient(nexus.service.invite())
    passes, secret = nexus.service.passes(), dict(nexus.rows("phone_id, relay_pass"))
    assert len(passes) == 32 and waiting
    assert set(passes[:18]) == {digest(secret[phone.phone_id]) for phone in living}
    assert passes[19:] == [digest(secret[phone.phone_id]) for phone in reversed(removed)][:13]


def test_nobody_gets_removed_while_the_list_cannot_be_read(migrated_factory, fake_clock, monkeypatch):
    nexus = World(migrated_factory, fake_clock)
    phone = nexus.connected()
    monkeypatch.setattr(SqlitePhoneRepository, "all", lambda self, uow: (_ for _ in ()).throw(OktoNexusError("DB_ERROR", "locked", {})))
    with pytest.raises(OktoNexusError):
        nexus.again()
    assert not nexus.service.loaded and not nexus.service.wanted()  # So the port stays closed.
    monkeypatch.undo()
    nexus.again()
    assert nexus.enter(phone)["session"]


def test_secrets_are_not_in_what_the_page_gets(nexus):
    nexus.relays = ("m3dzx6qzbbxcgkdjrozwdszhh4", ["relay1.example.com"])
    phone = nexus.connected()
    waiting = PhoneClient(nexus.service.invite())
    shown = json.dumps(nexus.service.describe())
    for secret in (phone.session, waiting.qr["s"][0], waiting.relay_pass, *nexus.rows("relay_pass, public_key")[0]):
        assert secret not in shown
