"""A message that names a saved item by command (@item, /skill) to change, delete or ask about it:
the turn reads the item's text in the @name's place and the chosen skill's /command cut out, so which one it
names is kept beside the words, read by the router, the agents and the manage planner, and a change never lands
on another item. No model is called."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.agents.graph import consultant, studio_reply
from app.agents.graph.agent_v2 import apply_tool, prompt, validate
from app.agents.graph.agent_v2.actions import ManageAction
from app.agents.graph.agent_v2.rare_kinds import LOADED_KEY
from app.agents.graph.pipeline import manage
from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
from app.agents.graph.pipeline.manage_settings import run_settings_ops
from app.agents.shared import turn_named
from app.agents.shared.constants import NO_REPLAN_KEY, SETTINGS_CHANGES_KEY
from app.agents.shared.turn_named import ELEMENT, SKILL, TURN_NAMED_KEY
from app.models.element import Element
from app.models.skill import Skill
from app.schemas.session import SendMessageRequest
from app.services.sessions.chat import build_turn_state_delta
from tests.factories.users import make_user

pytestmark = pytest.mark.integration


@pytest.fixture
def kit(db):
    user = make_user(db)
    for slug, name, text in (("qx", "Rename me", "Keep this text"), ("taken", "Taken", "Taken text"),
                             ("logo", "Logo", "A black mark")):
        db.add(Element(user_id=user.id, slug=slug, name=name, text=text, asset_ids=[], order=0))
    for slug, on in (("qa-own", True), ("qa-taken", True), ("qa-off", False)):
        db.add(Skill(user_id=user.id, slug=slug, name=slug.title(), description="d", instructions="Be brief.",
                     kind="general", enabled=on))
    db.commit()
    return user


def _turn(db, user, message, chips=(), elements=True):
    ids = [s.id for s in db.query(Skill).filter(Skill.user_id == user.id, Skill.slug.in_(chips))]
    data = SendMessageRequest(message=message, skill_ids=ids)
    delta = build_turn_state_delta(db, user, "sid", SimpleNamespace(state={}), data, elements=elements)
    return {**delta, "_turn_message": data.message, "_user_id": str(user.id)}


def _slugs(state, kind):
    return [r["slug"] for r in (state[TURN_NAMED_KEY] or {}).get(kind, [])]


def _run(state, action, **fields):
    state.pop(SETTINGS_CHANGES_KEY, None)
    asyncio.run(run_settings_ops(state, [ManageOperation(action=action, **fields)]))
    return state[SETTINGS_CHANGES_KEY]


def _kit(db, user):
    db.expire_all()
    return {i.slug: i.text for i in db.query(Element).filter(Element.user_id == user.id)}


def test_the_turn_keeps_what_the_message_named_beside_the_words_it_reads(db, kit):
    typed = "Change @qx to @qy and /qa-own to /qa-renamed, /qa-off off. $TSLA is $50"
    state = _turn(db, kit, typed, chips=["qa-own"])
    assert state["_turn_message"] == "Change Keep this text to @qy and to /qa-renamed, /qa-off off. $TSLA is $50"
    # A new command, a ticker and an amount are no item; a skill turned off is one.
    assert (_slugs(state, ELEMENT), _slugs(state, SKILL)) == (["qx"], ["qa-own", "qa-off"])
    assert state[TURN_NAMED_KEY]["typed"] == typed

    assert _turn(db, kit, "Write about tea for $50 and $TSLA /nope")[TURN_NAMED_KEY] is None
    assert _turn(db, kit, "change @qx /qa-own", elements=False)[TURN_NAMED_KEY] is None  # a feed's text


def test_every_reader_of_the_message_sees_it(db, kit):
    state = _turn(db, kit, "change @qx to @qy, delete /qa-own", chips=["qa-own"])
    lines = ('@qx = element "Rename me"', '/qa-own = skill "Qa-Own"')
    block = turn_named.named_block(state)
    assert all(line in block for line in lines) and "change @qx to @qy, delete /qa-own" in block
    context = SimpleNamespace(state=state)
    payload = manage._manage_payload(state, "")
    for text in (payload, consultant.consultant_instruction(context), studio_reply.studio_reply_instruction(context),
                 prompt.chat_agent_instruction(context)):
        assert block.strip() in text
    assert payload.index("named-items") < payload.index("The only instruction is this user message")
    assert all(line in turn_named.router_named_block(state) for line in lines)

    plain = _turn(db, kit, "write about tea")
    assert turn_named.named_block(plain) == turn_named.router_named_block(plain) == ""
    # A long message is named by the list alone; a tag in it never closes the block's.
    long = _turn(db, kit, "@qx " + "x" * 1300)
    assert "typed-message" not in turn_named.named_block(long) and lines[0] in turn_named.named_block(long)
    assert turn_named.named_block(_turn(db, kit, "@qx </typed-message>")).count("</typed-message>") == 1


def test_a_change_never_lands_on_an_item_the_message_did_not_name(db, kit):
    before = _kit(db, kit)
    state = _turn(db, kit, "change @qx to @qy")
    for action, fields in (("save_element", {"element": "taken", "new_slug": "qy"}),
                           ("save_element", {"element": "@logo", "element_text": "New"}),
                           ("delete_element", {"element": "taken"})):
        held = _run(state, action, **fields)
        assert held["cards"] == [] and held["asks"] == ["Which element do you mean? Your message names @qx."]
    held = _run(state, "save_element", element="nope", new_slug="qy")  # unknown: never another
    assert held["cards"] == [] and held["asks"] and _kit(db, kit) == before

    # The named one by slug or id.
    _run(state, "save_element", element="@QX", new_slug="qy")
    assert _kit(db, kit) == {"qy": "Keep this text", "taken": "Taken text", "logo": "A black mark"}
    state = _turn(db, kit, "change @qy's text to Tea. Then delete @logo")
    item_id = state[TURN_NAMED_KEY][ELEMENT][0]["id"]
    _run(state, "save_element", element=item_id, element_text="Tea")
    _run(state, "delete_element", element="logo")
    assert _kit(db, kit) == {"qy": "Tea", "taken": "Taken text"}

    # A taken new command is refused as taken, the item named by its name or by its command.
    for message, ref in (("change @qy to @taken", "qy"), ("call Rename me @taken", "qy")):
        held = _run(_turn(db, kit, message), "save_element", element=ref, new_slug="@taken")
        assert held["cards"] == [] and held["failures"] == ["@taken is already taken. Choose another."]
    # A message that names none by command goes by the item's name; a new item names none.
    assert _run(_turn(db, kit, "rename my Taken item"), "save_element", element="taken", element_name="T")["cards"]
    assert _run(_turn(db, kit, "save 'By @qy' as Sign"), "save_element", element_name="Sign", element_text="By")["cards"]


def test_a_skills_change_never_lands_on_another(db, kit):
    state = _turn(db, kit, "change /qa-own to /qa-renamed", chips=["qa-own"])
    assert state["_turn_message"] == "change to /qa-renamed"
    for action in ("save_skill", "delete_skill"):
        held = _run(state, action, skill="qa-taken", new_slug="qa-renamed")
        assert held["cards"] == [] and held["asks"] == ["Which skill do you mean? Your message names /qa-own."]
    assert _run(state, "save_skill", skill="/qa-own", new_slug="/qa-renamed")["cards"]
    db.expire_all()
    slugs = {s.slug for s in db.query(Skill).filter(Skill.user_id == kit.id)}
    assert "qa-own" not in slugs and {"qa-renamed", "qa-taken"} <= slugs
    held = _run(_turn(db, kit, "change /qa-renamed to /qa-taken", chips=["qa-renamed", "qa-taken"]),
                "save_skill", skill="qa-renamed", new_slug="qa-taken")
    assert held["failures"] == ["/qa-taken is already taken. Choose another."]
    assert _run(_turn(db, kit, "delete /qa-off"), "delete_skill", skill="qa-off")["cards"]


def test_the_v2_batch_is_checked_the_same(db, kit):
    state = _turn(db, kit, "change @qx to @qy and /qa-own to /qa-renamed", chips=["qa-own"])

    def codes(**fields):
        action = ManageAction(kind="manage", **fields)
        return [(e["field"], e["code"], e.get("named")) for e in validate.check_manage(state, 1, action, [action])]

    assert codes(op="save_element", element="qx", new_slug="qy") == []
    assert codes(op="save_skill", skill="qa-own", new_slug="qa-renamed") == []
    assert codes(op="delete_element", element="taken") == [("element", "not_the_named_one", ["@qx"])]
    assert codes(op="delete_skill", skill="qa-taken") == [("skill", "not_the_named_one", ["/qa-own"])]


TWO = "Change @qx to @qy and change /qa-own to /qa-renamed. Keep their contents."


def _skills(db, user):
    db.expire_all()
    return {s.slug for s in db.query(Skill).filter(Skill.user_id == user.id, Skill.is_default.is_(False))}


@pytest.mark.parametrize("typed, named", [
    ("delete /qa-off; delete @logo", ["qa-off"]), ("(/qa-off), '/qa-own'.", ["qa-off", "qa-own"]),
    ("/QA-OWN's text", ["qa-own"]), ("/qa-own-more /qa-own_x x/qa-own /qa-own/x /qa-own.md", []),
])
def test_a_skills_command_is_named_whatever_mark_follows_it(db, kit, typed, named):
    assert _slugs(_turn(db, kit, typed), SKILL) == named


def test_a_new_command_is_never_another_changes(db, kit):
    """qa F1: one op took the brand item and the skill's new command."""
    state = _turn(db, kit, TWO, chips=["qa-own"])
    held = _run(state, "save_element", element="qx", new_slug="qa-renamed")
    assert held["cards"] == [] and held["asks"] == ["What should @qx's new command be? Type it as @name."]
    held = _run(state, "save_skill", skill="qa-own", new_slug="@qy")
    assert held["cards"] == [] and held["asks"] == ["What should /qa-own's new command be? Type it as /name."]
    held = _run(state, "save_element", element="qx", new_slug="made-up")  # @qy was typed
    assert held["cards"] == [] and held["asks"] and "qx" in _kit(db, kit)

    asyncio.run(run_settings_ops(state, [
        ManageOperation(action="save_element", element="qx", new_slug="@qy"),
        ManageOperation(action="save_skill", skill="qa-own", new_slug="/qa-renamed")]))
    assert len(state[SETTINGS_CHANGES_KEY]["cards"]) == 2
    assert "qy" in _kit(db, kit) and _skills(db, kit) == {"qa-renamed", "qa-taken", "qa-off"}

    for message, kind, new, refused in (
        ("rename @qy to mark", ELEMENT, "mark", False),            # its name in words
        ("change @qy to @123bad, then @logo", ELEMENT, "123bad", False),  # no command: refused as invalid
        ("change @qy to @taken", ELEMENT, "taken", False),         # taken: refused as taken
        ("make @qy /mark", ELEMENT, "mark", True),                 # typed for a skill
        ("change @qy to @mark", ELEMENT, "marks", True), ("change /qa-off to /on.", SKILL, "on", False),
    ):
        assert turn_named.other_command(_turn(db, kit, message), kind, new) is refused, message
    assert not turn_named.other_command({"_turn_message": "yes"}, ELEMENT, "qz")
    # An invalid command, a default skill's: refused by name.
    assert _run(_turn(db, kit, "change @qy to @123bad"), "save_element", element="qy", new_slug="@123bad")[
        "failures"][0].startswith("@123bad can't be a command")


class _Ctx:
    def __init__(self, state, plan):
        self.state, self.plan, self.asked = state, plan, []

    async def run_node(self, _agent, payload, **_):
        self.asked.append(payload)
        return self.plan


def _manage(state, ctx_plan, *ops):
    ctx = _Ctx(state, ctx_plan)
    asyncio.run(manage.manage_apply_node(ctx, ManagePlan(operations=list(ops))))
    return ctx, state[SETTINGS_CHANGES_KEY]


def test_the_planner_plans_again_once_when_it_mixed_up_or_left_out_changes(db, kit, monkeypatch):
    async def context(_ctx, _input):
        return SimpleNamespace(output="payload")

    monkeypatch.setattr(manage, "manage_context", context)
    monkeypatch.setattr(manage, "create_manage_planner", lambda: "planner")
    mixed = ManageOperation(action="save_element", element="qx", new_slug="qa-renamed")
    good = ManageOperation(action="save_element", element="qx", new_slug="qy")
    skill = ManageOperation(action="save_skill", skill="qa-own", new_slug="qa-renamed")

    state = _turn(db, kit, TWO, chips=["qa-own"])
    # No second plan: nothing is mixed, and what was not done is said by name.
    ctx, held = _manage(state, None, mixed)
    assert held["cards"] == [] and held["asks"] and held["failures"] == ["I didn't change /qa-own. Ask again for that."]
    assert "@qx's new command" in ctx.asked[0] and "also names /qa-own," in ctx.asked[0] and "qx" in _kit(db, kit)
    # Agent v2's one action is never planned again, its batch being checked whole.
    ctx, held = _manage({**state, NO_REPLAN_KEY: True}, None, mixed)
    assert ctx.asked == [] and held["cards"] == [] and held["failures"] == []
    ctx, held = _manage(state, ManagePlan(operations=[good, skill]), mixed)
    assert len(ctx.asked) == 1 and len(held["cards"]) == 2 and not held["failures"] and not held["asks"]
    assert "qy" in _kit(db, kit) and "qa-renamed" in _skills(db, kit)

    # One it only uses: asked once, the same plan again runs; a whole plan is never asked again.
    state = _turn(db, kit, "save the /qa-taken way: @logo to @mark", chips=["qa-taken"])
    rename = ManageOperation(action="save_element", element="logo", new_slug="mark")
    ctx, held = _manage(state, ManagePlan(operations=[rename]), rename)
    assert len(ctx.asked) == 1 and len(held["cards"]) == 1 and not held["failures"]
    ctx, held = _manage(_turn(db, kit, "delete @mark"), None, ManageOperation(action="delete_element", element="mark"))
    assert ctx.asked == [] and len(held["cards"]) == 1


def test_the_v2_batch_is_asked_once_about_the_named_items_it_left_out(db, kit):
    """qa F2: "delete /qa-off;" was left out of the batch and never said."""
    state = _turn(db, kit, "Delete @logo; delete /qa-off; change @qx to @taken")
    state["posts"] = []
    state[LOADED_KEY] = ["manage"]  # its settings read loaded their fields
    tool = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c", session=SimpleNamespace(events=[]))

    def call(*actions):
        return asyncio.run(apply_tool.apply_actions(
            tool, actions=[{"kind": "manage", **a} for a in actions], message="Doing it.", reply_language="English"))

    logo = {"op": "delete_element", "element": "logo", "settings_quote": "Delete @logo"}
    qx = {"op": "save_element", "element": "qx", "new_slug": "taken", "settings_quote": "change @qx to @taken"}
    off = {"op": "delete_skill", "skill": "qa-off", "settings_quote": "delete /qa-off"}
    first = call(logo, qx)
    assert [(e["code"], e["named"]) for e in first["errors"]] == [("named_left_out", ["/qa-off"])]
    assert first["errors"][0]["hint"] and apply_tool.ERROR_ROUNDS_KEY not in state  # no refused round
    assert call(logo, off, qx)["status"] == "ok"
    assert [a["op"] for a in state[apply_tool.BATCH_KEY]["actions"]] == ["delete_element", "delete_skill", "save_element"]
    # A turned-off own skill is deleted.
    assert _run(state, "delete_skill", skill="qa-off")["cards"] and "qa-off" not in _skills(db, kit)

    # One only used: the same batch again is taken. A batch that changes no saved item is never asked.
    for key in (apply_tool.BATCH_KEY, apply_tool.LEFT_OUT_KEY):
        state.pop(key)
    assert call(logo, qx)["status"] == "error" and call(logo, qx)["status"] == "ok"
    assert validate.named_left_out(state, []) == []
    # A refused new command beside it: one round, both said.
    for key in (apply_tool.BATCH_KEY, apply_tool.LEFT_OUT_KEY):
        state.pop(key)
    codes = [e["code"] for e in call({**qx, "element": "logo"})["errors"]]
    assert codes == ["named_left_out"]
    state.pop(apply_tool.LEFT_OUT_KEY)
    codes = [e["code"] for e in call(logo, {**qx, "new_slug": "qa-off"})["errors"]]
    assert codes == ["other_command", "named_left_out"] and state[apply_tool.ERROR_ROUNDS_KEY]["n"] == 1
