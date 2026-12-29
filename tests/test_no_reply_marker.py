"""Which turn outputs decline a reply, and which messages the server wrote."""
import json

import pytest

from okto_nexus.domain.messages import is_no_reply, is_server_notice


@pytest.mark.parametrize("output", ["NO_REPLY", "  NO_REPLY nothing to add", "Done.\nNO_REPLY", "Done.\n\n`NO_REPLY`.\n\n"])
def test_marker_at_the_start_or_alone_on_the_last_line(output):
    assert is_no_reply(output)


@pytest.mark.parametrize("output", [None, "", "   ", "Done.", "NO_REPLY is a marker.\nHere is the answer."[9:],
                                    "Do not end with NO_REPLY", "A\nNO_REPLY\nB"])
def test_the_word_inside_an_answer_is_not_the_marker(output):
    assert not is_no_reply(output)


def test_server_notices_are_known_by_body_or_id():
    assert is_server_notice("msg_1", json.dumps({"kind": "handoff.lease_expired"}))
    assert is_server_notice("msg_claimant_contained_ab", "plain text")
    assert not is_server_notice("msg_1", "plain text")
    assert not is_server_notice("msg_1", json.dumps({"kind": "agent.status"}))
