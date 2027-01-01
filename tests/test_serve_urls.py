"""The address that `serve` prints must be one that a client can open (#103)."""
import json

import pytest

from okto_nexus.adapters.inbound.cli.serve import _mcp_json_snippet
from okto_nexus.domain.server_origin import reachable_host


@pytest.mark.parametrize("bind,shown", [
    ("0.0.0.0", "127.0.0.1"), ("::", "[::1]"), ("", "127.0.0.1"), ("127.0.0.1", "127.0.0.1"),
    ("192.168.1.20", "192.168.1.20"), ("::1", "[::1]"), ("nexus.local", "nexus.local"), ("localhost", "127.0.0.1"), ("[::1]", "[::1]"),
])
def test_a_wildcard_bind_is_never_printed_as_an_address(bind, shown):
    assert reachable_host(bind) == shown


def test_the_printed_mcp_configuration_uses_that_address():
    server = json.loads(_mcp_json_snippet("0.0.0.0", 8202, "key"))["mcpServers"]["okto-nexus"]
    assert server["url"] == "http://127.0.0.1:8202/mcp"
