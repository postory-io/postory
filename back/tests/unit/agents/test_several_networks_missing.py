"""A post for four networks with only X connected said three near-identical
paragraphs, one per network with no account. Every network with no account is one line."""

from app.agents.graph.pipeline.destination_account import MAIN, NONE, SEVERAL, _several_notes


def _pick(*missing):
    return {"platform": "x", "status": MAIN, "id": "c1", "username": "me",
            "also": [{"platform": p, "status": NONE} for p in missing]}


def test_three_networks_with_no_account_are_one_line():
    lines = _several_notes({}, _pick("threads", "linkedin", "bluesky"), 1)
    missing = [line for line in lines if "account connected" in line]
    assert len(missing) == 1
    assert missing[0].startswith("You have no Threads, LinkedIn or Bluesky account connected, so it is not on "
                                 "Threads, LinkedIn and Bluesky — connect them on the Channels page")


def test_one_network_keeps_its_line():
    lines = _several_notes({}, _pick("bluesky"), 2)
    assert lines[-1] == ("You have no Bluesky account connected, so these posts are not on Bluesky — connect one on "
                         "the Channels page, then pick it in Edit & Schedule on the post's card.")


def test_a_network_with_several_accounts_still_says_its_own_line():
    pick = _pick("threads")
    pick["also"].append({"platform": "linkedin", "status": SEVERAL, "handles": ["a", "b"]})
    lines = _several_notes({}, pick, 1)
    assert sum("account connected" in line for line in lines) == 1
    assert any("2 LinkedIn accounts" in line for line in lines)
