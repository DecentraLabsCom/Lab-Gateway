import json
import os
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet, InvalidToken

import rotate_secrets
from rotate_secrets import rotate_credentials


def _store(path: Path, key: bytes) -> None:
    token = Fernet(key).encrypt(
        json.dumps({"user": "station-user", "password": "station-password"}).encode()
    ).decode()
    path.write_text(json.dumps({"credentials": {"station-01": {"token": token}}}) + "\n")


def test_rotation_reencrypts_all_entries_and_keeps_private_backup(tmp_path, monkeypatch):
    monkeypatch.delenv("OPS_SECRETS_KEY", raising=False)
    monkeypatch.delenv("OPS_SECRETS_KEY_FILE", raising=False)
    # Keep filesystem ACLs outside this data migration test. Its temporary
    # directory must remain accessible to the test runner after rotation.
    hardened = []
    monkeypatch.setattr(rotate_secrets, "_harden_windows_file", hardened.append)
    old_key = Fernet.generate_key()
    old_key_file = tmp_path / "ops-secrets.key"
    old_key_file.write_bytes(old_key + b"\n")
    credentials_file = tmp_path / "winrm-credentials.json"
    _store(credentials_file, old_key)
    new_key_file = tmp_path / "ops-secrets.next.key"
    backup_dir = tmp_path / "backups" / "rotation-1"

    count = rotate_credentials(credentials_file, old_key_file, new_key_file, backup_dir)

    assert count == 1
    new_key = new_key_file.read_bytes().strip()
    encrypted = json.loads(credentials_file.read_text())["credentials"]["station-01"]["token"]
    assert Fernet(new_key).decrypt(encrypted.encode())
    with pytest.raises(InvalidToken):
        Fernet(old_key).decrypt(encrypted.encode())
    assert (backup_dir / credentials_file.name).exists()
    assert (backup_dir / old_key_file.name).exists()
    assert set(hardened) == {
        credentials_file, new_key_file, backup_dir,
        backup_dir / credentials_file.name, backup_dir / old_key_file.name,
    }
    if os.name != "nt":
        assert os.stat(credentials_file).st_mode & 0o077 == 0
        assert os.stat(new_key_file).st_mode & 0o077 == 0


def test_rotation_rejects_corrupt_entry_without_mutating_files(tmp_path, monkeypatch):
    monkeypatch.delenv("OPS_SECRETS_KEY", raising=False)
    monkeypatch.delenv("OPS_SECRETS_KEY_FILE", raising=False)
    old_key = Fernet.generate_key()
    old_key_file = tmp_path / "ops-secrets.key"
    old_key_file.write_bytes(old_key)
    credentials_file = tmp_path / "winrm-credentials.json"
    credentials_file.write_text(json.dumps({"credentials": {"broken": {"token": "not-fernet"}}}))
    before = credentials_file.read_bytes()
    new_key_file = tmp_path / "ops-secrets.next.key"

    with pytest.raises(RuntimeError, match="No se pudo descifrar"):
        rotate_credentials(
            credentials_file,
            old_key_file,
            new_key_file,
            tmp_path / "backups" / "rotation-2",
        )

    assert credentials_file.read_bytes() == before
    assert not new_key_file.exists()


def test_rotation_uses_environment_key_file_and_precreated_next_key(tmp_path, monkeypatch):
    old_key = Fernet.generate_key()
    current = tmp_path / "mounted.key"
    current.write_bytes(old_key)
    new_key = Fernet.generate_key()
    next_key = tmp_path / "next.key"
    next_key.write_bytes(new_key)
    store = tmp_path / "credentials.json"
    _store(store, old_key)
    backup = tmp_path / "backup"
    monkeypatch.delenv("OPS_SECRETS_KEY", raising=False)
    monkeypatch.setenv("OPS_SECRETS_KEY_FILE", str(current))
    monkeypatch.setattr(rotate_secrets, "_harden_windows_file", lambda _path: None)

    assert rotate_credentials(store, tmp_path / "absent.key", next_key, backup) == 1
    assert next_key.read_bytes().strip() == new_key
    token = json.loads(store.read_text())["credentials"]["station-01"]["token"]
    assert json.loads(Fernet(new_key).decrypt(token.encode())) == {
        "user": "station-user", "password": "station-password",
    }
    assert sorted(path.name for path in backup.iterdir()) == [store.name]


@pytest.mark.parametrize(
    ("old_key", "contents", "message"),
    [
        ("", '{"credentials": {}}', "No se encontr"),
        ("not-a-key", '{"credentials": {}}', "clave actual"),
        ("not-a-key", '{', "No se pudo leer"),
        ("not-a-key", '{"credentials": []}', "credentials"),
    ],
)
def test_invalid_rotation_configuration_preserves_original_store(tmp_path, monkeypatch, old_key, contents, message):
    monkeypatch.delenv("OPS_SECRETS_KEY_FILE", raising=False)
    monkeypatch.setenv("OPS_SECRETS_KEY", old_key)
    store = tmp_path / "credentials.json"
    store.write_text(contents)

    with pytest.raises(RuntimeError, match=message):
        rotate_credentials(store, tmp_path / "old.key", tmp_path / "new.key", tmp_path / "backup")

    assert store.read_text() == contents
    assert not (tmp_path / "new.key").exists()
    assert not (tmp_path / "backup").exists()


def test_precreated_invalid_next_key_does_not_overwrite_the_active_store(tmp_path, monkeypatch):
    old_key = Fernet.generate_key()
    store = tmp_path / "credentials.json"
    _store(store, old_key)
    original = store.read_bytes()
    next_key = tmp_path / "next.key"
    next_key.write_text("not-a-fernet-key")
    monkeypatch.setenv("OPS_SECRETS_KEY", old_key.decode())

    with pytest.raises(RuntimeError, match="nueva clave"):
        rotate_credentials(store, tmp_path / "unused.key", next_key, tmp_path / "backup")

    assert store.read_bytes() == original
    assert next_key.read_text() == "not-a-fernet-key"
    assert not (tmp_path / "backup").exists()


def test_rotation_does_not_start_when_the_store_is_missing(tmp_path):
    with pytest.raises(RuntimeError, match="No existe el almac"):
        rotate_credentials(tmp_path / "missing.json", tmp_path / "old.key",
                           tmp_path / "next.key", tmp_path / "backup")
    assert list(tmp_path.iterdir()) == []


def test_main_returns_error_status_if_parser_error_hook_returns(tmp_path, monkeypatch):
    def fail_rotation(*_args):
        raise RuntimeError("rotation failed")

    monkeypatch.setattr(rotate_secrets, "rotate_credentials", fail_rotation)
    monkeypatch.setattr(rotate_secrets.argparse.ArgumentParser, "error", lambda _self, _message: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "rotate_secrets",
            "--credentials-file",
            str(tmp_path / "credentials.json"),
            "--old-key-file",
            str(tmp_path / "old.key"),
            "--new-key-file",
            str(tmp_path / "new.key"),
        ],
    )

    assert rotate_secrets.main() == 2
