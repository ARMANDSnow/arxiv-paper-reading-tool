"""Tests for app.services.auth module."""
from __future__ import annotations

import sqlite3
import pytest
from app.services.auth import (
    register_user,
    authenticate_user,
    public_user,
    InvalidCredentialsError,
)


@pytest.fixture
def test_db():
    """Create a test in-memory database with the schema."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS library_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            parent_id INTEGER REFERENCES library_folders(id) ON DELETE RESTRICT,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            is_system INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, parent_id, name)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS library_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            folder_id INTEGER NOT NULL REFERENCES library_folders(id) ON DELETE RESTRICT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, paper_id, folder_id)
        )
    """)
    conn.commit()
    yield conn
    conn.close()


class TestPublicUser:
    def test_returns_only_id_and_username(self):
        user = {"id": 1, "username": "testuser", "password_hash": "secret", "is_active": 1}
        result = public_user(user)
        assert result == {"id": 1, "username": "testuser"}

    def test_handles_sqlite_row(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE t (id INT, username TEXT)")
        conn.execute("INSERT INTO t VALUES (1, 'test')")
        conn.commit()
        row = conn.execute("SELECT * FROM t").fetchone()
        result = public_user(row)
        assert result == {"id": 1, "username": "test"}
        conn.close()

    def test_int_conversion(self):
        user = {"id": "5", "username": "user"}
        result = public_user(user)
        assert result["id"] == 5
        assert isinstance(result["id"], int)


class TestRegisterUser:
    def test_register_new_user(self, test_db):
        user = register_user(test_db, "testuser", "password123")
        assert user["username"] == "testuser"
        assert "id" in user
        assert "password_hash" not in user

    def test_register_strips_username(self, test_db):
        user = register_user(test_db, "  testuser2  ", "password123")
        assert user["username"] == "testuser2"

    def test_register_duplicate_username(self, test_db):
        register_user(test_db, "testuser", "password123")
        with pytest.raises(Exception):
            register_user(test_db, "testuser", "password456")


class TestAuthenticateUser:
    def test_authenticate_valid(self, test_db):
        register_user(test_db, "testuser", "password123")
        user = authenticate_user(test_db, "testuser", "password123")
        assert user["username"] == "testuser"

    def test_authenticate_wrong_password(self, test_db):
        register_user(test_db, "testuser", "password123")
        with pytest.raises(InvalidCredentialsError):
            authenticate_user(test_db, "testuser", "wrongpassword")

    def test_authenticate_nonexistent_user(self, test_db):
        with pytest.raises(InvalidCredentialsError):
            authenticate_user(test_db, "nonexistent", "password123")

    def test_authenticate_inactive_user(self, test_db):
        register_user(test_db, "testuser", "password123")
        test_db.execute("UPDATE users SET is_active = 0 WHERE username = 'testuser'")
        test_db.commit()
        with pytest.raises(InvalidCredentialsError):
            authenticate_user(test_db, "testuser", "password123")

    def test_authenticate_strips_username(self, test_db):
        register_user(test_db, "testuser", "password123")
        user = authenticate_user(test_db, "  testuser  ", "password123")
        assert user["username"] == "testuser"


class TestInvalidCredentialsError:
    def test_is_value_error(self):
        assert issubclass(InvalidCredentialsError, ValueError)

    def test_message(self):
        with pytest.raises(InvalidCredentialsError, match="invalid username or password"):
            raise InvalidCredentialsError("invalid username or password")