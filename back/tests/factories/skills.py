"""Skills of a user's own for tests that need several.

The app seeds one default now (Post format); a test that needs a few skills to
pick, chip or route makes them here — under the slugs the six old defaults had,
so the test reads as before — as the user's own (``is_default`` false, chosen by their "when to use").
Import from the module: ``from tests.factories.skills import make_skills``.
"""

from __future__ import annotations

import uuid

from app.models.skill import Skill

#: slug -> (name, kind): the old defaults' slugs and kinds, as own test skills.
TEST_SKILLS: dict[str, tuple[str, str]] = {
    "hook-first": ("Hook first", "general"),
    "thread-builder": ("Thread builder", "general"),
    "repurpose-everywhere": ("Repurpose everywhere", "general"),
    "no-ai-isms": ("No AI-isms", "general"),
    "profile-avatar": ("Profile avatar", "image"),
    "quote-card": ("Quote card", "image"),
}


def make_skills(db, user_id, *slugs: str) -> list[Skill]:
    """The user's own skills with these slugs (all of :data:`TEST_SKILLS` when none is
    named), after their other skills, committed; returned in the order named."""
    from sqlalchemy import func

    last = db.query(func.max(Skill.order)).filter(Skill.user_id == user_id).scalar()
    start = (last if last is not None else -1) + 1
    rows = []
    for index, slug in enumerate(slugs or tuple(TEST_SKILLS)):
        name, kind = TEST_SKILLS.get(slug, (slug.replace("-", " ").capitalize(), "general"))
        rows.append(Skill(
            id=uuid.uuid4(), user_id=user_id, name=name, slug=slug, kind=kind,
            description=f"Use when the request asks for {name.lower()}.",
            instructions=f"Do {name.lower()}.", is_default=False, enabled=True,
            order=start + index,
        ))
    db.add_all(rows)
    db.commit()
    return rows
