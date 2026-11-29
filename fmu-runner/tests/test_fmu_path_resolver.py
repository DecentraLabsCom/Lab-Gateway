from pathlib import Path

import pytest

from fmu_path_resolver import FmuPathResolutionError, resolve_fmu_path


def _identity(value: str) -> str:
    return value


def _assert_not_found(callback) -> None:
    with pytest.raises(FmuPathResolutionError) as exc_info:
        callback()
    assert exc_info.value.status_code == 404


def test_resolves_a_direct_access_key_from_directory_entries(tmp_path: Path) -> None:
    fmu = tmp_path / "demo.fmu"
    fmu.write_bytes(b"FMU")

    resolved = resolve_fmu_path("demo.fmu", tmp_path, validate_access_key=_identity)

    assert resolved == fmu.resolve()


def test_resolves_an_authorized_nested_access_key(tmp_path: Path) -> None:
    nested_fmu = tmp_path / "local-demos" / "water-tank" / "linux64" / "model.fmu"
    nested_fmu.parent.mkdir(parents=True)
    nested_fmu.write_bytes(b"FMU")

    resolved = resolve_fmu_path(
        "local-demos/water-tank/linux64/model.fmu",
        tmp_path,
        validate_access_key=_identity,
    )

    assert resolved == nested_fmu.resolve()


def test_resolves_a_legacy_filename_from_one_provider_directory(tmp_path: Path) -> None:
    provider_dir = tmp_path / "0xprovider"
    provider_dir.mkdir()
    fmu = provider_dir / "demo.fmu"
    fmu.write_bytes(b"FMU")

    resolved = resolve_fmu_path("demo.fmu", tmp_path, validate_access_key=_identity)

    assert resolved == fmu.resolve()


def test_rejects_a_missing_data_root_before_lookup(tmp_path: Path) -> None:
    missing_root = tmp_path / "not-created"

    with pytest.raises(FmuPathResolutionError) as exc_info:
        resolve_fmu_path("demo.fmu", missing_root, validate_access_key=_identity)

    assert exc_info.value.status_code == 503


def test_rejects_an_overlong_access_key_before_validation(tmp_path: Path) -> None:
    def validator(_value: str) -> str:
        raise AssertionError("oversized keys must be rejected before validation")

    with pytest.raises(FmuPathResolutionError) as exc_info:
        resolve_fmu_path("a" * 252 + ".fmu", tmp_path, validate_access_key=validator)

    assert exc_info.value.status_code == 400


@pytest.mark.parametrize(
    "access_key",
    [
        "missing.fmu",
        "local-demos/missing/model.fmu",
        "plain-file.fmu/child.fmu",
        "local-demos/water-tank",
    ],
)
def test_missing_or_non_file_access_keys_return_not_found(tmp_path: Path, access_key: str) -> None:
    (tmp_path / "plain-file.fmu").write_bytes(b"not a directory")
    (tmp_path / "local-demos" / "water-tank").mkdir(parents=True)

    _assert_not_found(
        lambda: resolve_fmu_path(access_key, tmp_path, validate_access_key=_identity)
    )


def test_rejects_a_nested_symlink_that_escapes_the_fmu_root(tmp_path: Path) -> None:
    external_root = tmp_path.parent / f"{tmp_path.name}-external"
    external_root.mkdir()
    (external_root / "secret.fmu").write_bytes(b"outside")
    link = tmp_path / "external"
    try:
        link.symlink_to(external_root, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"directory symlinks are unavailable: {exc}")

    _assert_not_found(
        lambda: resolve_fmu_path("external/secret.fmu", tmp_path, validate_access_key=_identity)
    )


def test_ignores_a_direct_symlink_to_a_file_outside_the_fmu_root(tmp_path: Path) -> None:
    outside_fmu = tmp_path.parent / f"{tmp_path.name}-outside.fmu"
    outside_fmu.write_bytes(b"outside")
    link = tmp_path / "demo.fmu"
    try:
        link.symlink_to(outside_fmu)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"file symlinks are unavailable: {exc}")

    _assert_not_found(
        lambda: resolve_fmu_path("demo.fmu", tmp_path, validate_access_key=_identity)
    )
