"""check_post's pure facts: length and repair, findings, figures, refusals."""

from types import SimpleNamespace

from app.mcp import post_check_ops as ops

X = SimpleNamespace(id=None, platform="x", reply_permission=True, platform_username=None)


def _check(parts, platform="x", limit=280, source_text=None, conn=X):
    return ops.assemble(platform, limit, parts, conn, source_text=source_text, recent=[])


def test_over_limit_part_gets_repair_facts():
    sentence = "This sentence is exactly fifty characters long ok. "
    text = (sentence * 6).strip()  # 305 chars, sentence ends every 51
    out = _check([text])
    part = out["parts"][0]
    assert out["fits"] is False
    assert part["chars"] == 305 and part["over_by"] == 25 and part["target_max"] == 260
    assert part["clean_cut"]["chars"] == 254 and part["clean_cut"]["cut_at"] == "sentence"
    assert part["clean_cut"]["text"].endswith("long ok.")
    split = part["thread_split"]["parts"]
    assert len(split) == 2 and all(p["chars"] <= 280 for p in split)
    assert " ".join(p["text"] for p in split) == text
    assert out["repair_note"]


def test_one_long_sentence_is_cut_at_a_word_end_never_mid_word():
    text = " ".join(["word"] * 80)  # 399 chars, no sentence end
    part = _check([text])["parts"][0]
    cut = part["clean_cut"]
    assert cut["cut_at"] == "word" and cut["chars"] <= 280 and cut["text"].endswith("word")
    assert all(p["text"].split() == ["word"] * len(p["text"].split())
               for p in part["thread_split"]["parts"])


def test_split_keeps_paragraph_breaks():
    text = ("First paragraph sentence here. " * 5).strip() + "\n\n" + ("Second one. " * 15).strip()
    parts = _check([text])["parts"][0]["thread_split"]["parts"]
    assert all(p["chars"] <= 280 for p in parts) and len(parts) >= 2


def test_platform_only_x_premium_gets_long_post_limit():
    out = ops.check(None, ["a" * 1000], None, "x_premium", None)
    assert out["platform"] == "x" and out["limit_per_part"] == 25000 and out["fits"]


def test_a_link_counts_23_and_plain_chars_differ():
    text = "Read this " + "https://example.com/" + "a" * 200
    part = _check([text])["parts"][0]
    assert part["chars"] == 33 and part["plain_chars"] == len(text) and part["fits"]


def test_fitting_post_has_no_repair_keys():
    part = _check(["Short post."])["parts"][0]
    assert part == {"part": 1, "chars": 11, "limit": 280, "fits": True,
                    "entities": {"hashtags": 0, "mentions": 0, "links": 0, "emoji": 0}}


def test_publish_refusals_reuse_the_delivery_collector():
    out = _check(["Link first https://example.com", ""])
    codes = {i["code"] for i in out["publish_refusals"]}
    assert "empty_part" in codes
    assert "link_in_first_part" not in codes


def test_findings_markdown_placeholder_numbering_em_dash():
    out = _check(["1/2 **Bold** hook — here", "See [link] for more 2/2"])
    codes = {(f["part"], f["code"]) for f in out["findings"]}
    assert {(1, "markdown"), (1, "numbering"), (1, "em_dash"), (2, "placeholder"),
            (2, "numbering")} <= codes


def test_a_word_is_never_a_placeholder():
    """Only placeholder syntax is a finding; a word like TODO is the host model's to read."""
    out = _check(["TODO: ship it, TBD later, XXX marks the spot"])
    assert "placeholder" not in {f["code"] for f in out["findings"]}


def test_figures_not_in_source():
    post = ["80% of founders grow 3x faster, says our 2025 data. Top 5 tips."]
    out = _check(post, source_text="We grew 3x in 2025.")
    assert [f["figure"] for f in out["figures"]["not_in_source"]] == ["80%"]
    assert _check(post)["figures"]["source_given"] is False
    assert "figures" not in _check(["Top 5 tips."], source_text="")


def test_bluesky_counts_graphemes():
    out = _check(["🇺🇦" * 300], platform="bluesky", limit=300,
                 conn=SimpleNamespace(id=None, platform="bluesky", reply_permission=True,
                                      platform_username=None))
    assert out["parts"][0]["chars"] == 300 and out["fits"]


def test_mastodon_account_limit_reaches_draft_check_and_brief(monkeypatch):
    from app import database
    from app.mcp import common, drafts_ops, writing_brief_ops

    conn = SimpleNamespace(id=None, platform="mastodon", platform_username="writer",
                           platform_auth_meta={"max_characters": 700})
    text = "a" * 600
    monkeypatch.setattr(database, "SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(common, "read_scope_connections", lambda *args: ([conn], [], None))
    checked = ops.check(SimpleNamespace(scopes=[]), [text], "connection", None, None)
    assert checked["limit_per_part"] == 700 and checked["fits"]
    assert not ops.check(None, [text], None, "mastodon", None)["fits"]
    assert drafts_ops._part_lengths(conn, [text])[0]["fits"]
    assert writing_brief_ops.platform_facts(conn)["max_chars_per_post"] == 700


def test_thread_repair_only_for_accounts_that_can_send_the_parts():
    from app.mcp import drafts_ops, writing_brief_ops

    for platform in ("linkedin", "threads"):
        conn = SimpleNamespace(id=None, platform=platform, platform_username=None, reply_permission=False)
        brief = writing_brief_ops.platform_facts(conn)
        text = "some words " * brief["max_chars_per_post"]
        assert "thread_split" not in drafts_ops._part_lengths(conn, [text])[0]
        assert "thread_split" not in _check([text], platform, brief["max_chars_per_post"], conn=conn)["parts"][0]
        assert "parts_needed_as_thread" not in writing_brief_ops.length_facts(text, brief, "format")


def test_bare_instagram_can_suggest_a_thread_without_inventing_an_account_grant():
    text = "One. " * 441
    assert ops.check(None, [text], None, "instagram", None)["parts"][0]["thread_split"]
    account = SimpleNamespace(platform="instagram", id=None, granted_scopes="", platform_username="acme")
    assert "thread_split" not in _check([text], "instagram", 2200, conn=account)["parts"][0]
