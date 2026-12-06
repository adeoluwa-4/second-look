"""Pending item and connection handling against Postgres (M2-INT-06, Ade on #95).

Marked ``db``: skipped unless DATABASE_URL is set in the process environment. Resets and
uses the ``test`` schema only.
"""

from uuid import uuid4

import db_migrate
import pytest
from secondlook_api.store.db import Database
from secondlook_shared.config import load_settings

pytestmark = pytest.mark.db


def test_pending_item_get_set_clear_and_reopen() -> None:
    assert db_migrate.run("test", reset=True) == 0
    db = Database(load_settings(), schema="test")
    a, b = uuid4(), uuid4()
    with db.stores() as (_, conversations):
        assert conversations.get_pending(a) is None  # no row yet
        conversations.set_pending(a, " Keys ")
        conversations.set_pending(b, "wallet")
        assert conversations.get_pending(a) == "keys"
        conversations.set_pending(a, None)
        assert conversations.get_pending(a) is None
        assert conversations.get_pending(b) == "wallet"
    db.close()  # the next request reopens the connection lazily
    with db.stores() as (_, conversations):
        assert conversations.get_pending(b) == "wallet"
    db.close()
