from __future__ import annotations
from sqlalchemy import text
from sqlalchemy.orm import Session
from tests.sending import a_draft, a_profile, connect_mailbox, open_window
from tests.world import build_world, give_address


def test_smoke(session: Session, make_user) -> None:
    from margin.deliver import outbox as outbox_mod
    user = make_user("smoke@example.invalid")
    world = build_world(session)
    give_address(session, world.person_id, "me@example.invalid")
    open_window(session, user)
    connect_mailbox(session, user)
    profile = a_profile(session, user)
    draft = a_draft(session, user_id=user, person_id=world.person_id, profile_id=profile)
    q = outbox_mod.enqueue(session, user_id=user, draft_id=draft)
    session.commit()
    print(q)
    assert q.created
