"""A real Nexus with the mobile app on, the person at its computer, and phones. Only for tests."""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
import time
from pathlib import Path

from phone_client import PhoneClient, free_port

UI = {"x-nexus-ui": "1"}


class Nexus:
    """``world`` is the one of ``test_agent_console_answers.py``: its harness is a program of the tests."""

    def __init__(self, world, *, on=True, **settings):
        self.world, config = world, world.deps.config
        self._on = on
        given = {"mobile_port": free_port(), "mobile_host": "127.0.0.1", "machine_port": free_port(),
                 "machine_host": "127.0.0.1"} | settings
        for name, value in given.items():
            setattr(config, name, value)
        self.port = config.mobile_port
        self.here = world.client()

    def __enter__(self):
        self.here.__enter__()
        self.app = self.here.app
        if self._on and not self.world.deps.config.mobile_app_enabled:  # Else it is already saved.
            self.set(mobile_app_enabled=True)
        return self

    def __exit__(self, *error):
        return self.here.__exit__(*error)

    def go(self, method, path, body=None, status=200):
        answer = self.here.request(method, "/api/v1" + path, json=body, headers=UI)
        assert answer.status_code == status, answer.text
        return answer.json().get("data" if status == 200 else "error")

    def phones(self):
        return self.go("GET", "/phones")

    def set(self, **changes):
        return self.go("PATCH", "/settings", changes)["applied"]

    def file(self, name="a.mp4", data=b"x", *, size=None, kind="file", agent=None):
        """What ``agent`` uploaded: ``(path of its content, the stored file)``. ``size`` fills it with zeros that need no disk."""
        from okto_nexus.adapters.inbound.mcp.tools.artifacts import build_service

        source, service = self.world.project / name, build_service(self.world.deps)
        source.write_bytes(data)
        made = service.artifact_put(project_root=str(self.world.project), artifact_type=kind, name=name, path=str(source), agent_id=agent)
        stored = Path(service.stored_file_for_operator(workspace_id="all", artifact_id=made["artifact_id"]).local_path)
        if size is not None:
            os.truncate(stored, size)
        return f"/api/v1/artifacts/{made['artifact_id']}/content?workspace={made['workspace_id']}", stored

    async def pair(self, phone=None, **more) -> PhoneClient:
        """A phone that shows its code. With a new QR code it can be one that Nexus knows."""
        found = PhoneClient(self.go("POST", "/phones/connect")["qr"], **more)
        if phone is not None:
            phone.qr, phone.addresses = found.qr, found.addresses
            found = phone
        code = await found.pair()
        self.pending = self.phones()["pending"]
        assert self.pending["code"] == code
        return found

    async def connect(self, phone=None, **more) -> PhoneClient:
        phone = await self.pair(phone, **more)
        self.go("POST", f"/phones/pending/{self.pending['id']}/allow")
        assert (await phone.wait())["state"] == "allowed"
        phone.challenge = None
        assert (await phone.enter()).status == 200
        return phone

    def connected(self, **more) -> PhoneClient:
        return asyncio.run(self.connect(**more))

    def is_open(self) -> bool:
        async def probe():
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", self.port)
            except OSError:
                return False
            writer.close()
            return True

        return asyncio.run(probe())


@contextlib.contextmanager
def served(deps, **more):
    """The web server of Nexus with a real port, for a browser or for its log."""
    import uvicorn

    from okto_nexus.adapters.inbound.http.app import build_app

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(build_app(deps, bind_port=port), host="127.0.0.1", port=port, ws="wsproto", **({"log_level": "warning"} | more)))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        ends = time.monotonic() + 20
        while not server.started:
            assert thread.is_alive() and time.monotonic() < ends, "Nexus does not start."
            time.sleep(0.02)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(20)


async def until(check, seconds=8.0):
    """``check`` can block for a moment: Nexus runs in another thread."""
    ends = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < ends, "It did not happen in time."
        await asyncio.sleep(0.02)
    return found
