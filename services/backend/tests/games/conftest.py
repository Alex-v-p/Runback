import pytest
from sqlalchemy.orm import Session

from tests.games.library import Library


@pytest.fixture
def library(db: Session) -> Library:
    return Library(db)
