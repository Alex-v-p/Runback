from datetime import timedelta

from sqlalchemy.orm import Session

from runback.auth.service import csrf_token_matches, find_active_session, start_session


def test_a_started_session_is_found_by_its_token_only(db: Session):
    issued = start_session(db, lifetime=timedelta(hours=1))

    assert find_active_session(db, issued.token) is issued.session
    assert find_active_session(db, issued.session.token_hash) is None
    assert csrf_token_matches(issued.session, issued.csrf_token)
    assert not csrf_token_matches(issued.session, issued.token)


def test_plain_tokens_are_not_stored_or_printed(db: Session):
    issued = start_session(db, lifetime=timedelta(hours=1))

    assert issued.token not in (issued.session.token_hash, issued.session.csrf_token_hash)
    assert issued.token not in repr(issued)
