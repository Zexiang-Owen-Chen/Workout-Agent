"""Migration, identity isolation, and outbound Linq contract tests."""

from contextlib import closing
import sqlite3

import pytest

import database
import linq_client
import message_handler
import services


def test_v5_database_upgrade_preserves_phone_and_records(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_NAME", str(tmp_path / "migration.db"))
    database.init_db()
    old = services.register_user({"name": "Existing", "phone": "+447700900111"})
    services.create_user_record("body_metrics", old["id"], {
        "date": "2026-12-17", "weight_kg": 75,
    })
    with closing(database.get_connection()) as conn:
        # Recreate the schema state immediately before the additive v6 migration.
        conn.execute("DROP TRIGGER linq_phone_no_email_update")
        conn.execute("DROP VIEW linq_recipients")
        conn.execute("DROP TABLE linq_email_identities")
        conn.execute("PRAGMA user_version = 5")
        conn.commit()

    database.init_db()
    database.init_db()  # startup migration is idempotent
    assert services.find_user_by_phone(old["phone"])["id"] == old["id"]
    assert services.list_user_records("body_metrics", old["id"])[0]["weight_kg"] == 75
    new = message_handler.get_or_create_user("new@example.com")
    assert new["id"] != old["id"]
    assert new["phone"] is None

    with closing(database.get_connection()) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        recipients = dict(conn.execute("SELECT id, recipient FROM linq_recipients"))
        assert recipients[old["id"]] == old["phone"]
        assert recipients[new["id"]] == "new@example.com"


def test_contact_linking_requires_verification(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_NAME", str(tmp_path / "identity.db"))
    database.init_db()

    phone = services.register_user({
        "name": "Existing", "phone": "+447700900112",
        "handle": "same@example.com",
    })
    email = message_handler.get_or_create_user("same@example.com")
    assert phone["id"] != email["id"]  # profile handles cannot claim an identity

    with pytest.raises(services.InvalidDataError):
        services.update_user_profile(email["id"], {"phone": "+447700900113"})
    with closing(database.get_connection()) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO linq_email_identities(user_id, email) VALUES (?, ?)",
                (phone["id"], "other@example.com"),
            )
        conn.rollback()

    with pytest.raises(services.InvalidDataError):
        services.update_user_profile(phone["id"], {"imessage_email": "fake@example.com"})


def test_linq_outbound_email_is_recipient_handle(monkeypatch):
    monkeypatch.setenv("LINQ_API_TOKEN", "test-only-token")
    monkeypatch.setenv("LINQ_PHONE_NUMBER", "+12025550101")
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"accepted": True}

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr(linq_client.httpx, "post", post)
    assert linq_client.send_message(
        "receive@example.com", "Hello", idempotency_key="email-test-id",
    ) == {"accepted": True}
    assert calls[0][1]["json"]["to"] == ["receive@example.com"]
    assert calls[0][1]["json"]["from"] == "+12025550101"
    assert calls[0][1]["json"]["message"]["idempotency_key"] == "email-test-id"
