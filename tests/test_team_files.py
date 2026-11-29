"""The team file area (M1-8): allowlisted roots, traversal, streaming upload.

FileArea's path policy is tested directly; the routes over a real socket.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from openai4s.server.file_area import FileArea, FileAreaError
from tests.test_team_auth_routes import (  # noqa: F401  (fixture reuse)
    _fast_pbkdf2,
    _get,
    _login,
    _speak,
    _TeamDaemon,
)

# -- FileArea path policy -----------------------------------------------------


def test_unconfigured_area_refuses_everything(tmp_path):
    area = FileArea([])
    assert not area.configured
    with pytest.raises(FileAreaError) as e:
        area.resolve(str(tmp_path))
    assert e.value.code == "no_data_roots"


def test_resolution_is_contained(tmp_path):
    root = tmp_path / "datasets"
    root.mkdir()
    (root / "a.txt").write_text("x")
    area = FileArea([root])

    assert area.resolve(str(root / "a.txt")) == (root / "a.txt").resolve()
    for outside in (
        "/etc/passwd",
        str(tmp_path),  # the parent of the root
        str(root / ".." / "other"),
        str(root) + "-sibling",  # prefix-string trap: /x/datasets-sibling
    ):
        with pytest.raises(FileAreaError) as e:
            area.resolve(outside)
        assert e.value.status == 404, outside


def test_symlink_escape_is_refused(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("s")
    (root / "link").symlink_to(secret)
    area = FileArea([root])
    with pytest.raises(FileAreaError):
        area.resolve(str(root / "link"))


def test_upload_target_rules(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    area = FileArea([root])
    assert area.resolve_upload_target(str(root), "ok.txt") == root / "ok.txt"
    for bad in ("", ".", "..", "a/b", "a\\b", "a\x00b"):
        with pytest.raises(FileAreaError):
            area.resolve_upload_target(str(root), bad)
    with pytest.raises(FileAreaError):
        area.resolve_upload_target("/etc", "x")


def test_listing_shape(tmp_path):
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    (root / "b.txt").write_text("bb")
    area = FileArea([root])
    roots = area.list_roots()
    assert roots["roots"][0]["path"] == str(root.resolve())
    listing = area.list_dir(str(root))
    names = [e["name"] for e in listing["entries"]]
    assert names == ["sub", "b.txt"]  # dirs first
    assert listing["entries"][1]["size"] == 2


# -- the routes ---------------------------------------------------------------


@pytest.fixture()
def daemon(tmp_path: Path):
    root = tmp_path / "datasets"
    root.mkdir()
    (root / "hello.txt").write_bytes(b"hello world")
    node = _TeamDaemon(tmp_path / "home", data_roots=[root])
    node.seed_user("alice", "fake-pw-a")
    node.seed_user("bob", "fake-pw-b")
    node.seed_user("visitor", "fake-pw-v", role="guest")
    node.root = root
    try:
        yield node
    finally:
        node.close()


def _body_json(raw: bytes) -> dict:
    return json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))


def test_list_roots_and_dir(daemon):
    cookie = _login(daemon, "alice", "fake-pw-a")
    status, raw = _get(daemon.port, "/api/v1/files", cookie=cookie)
    assert status == 200
    assert _body_json(raw)["roots"][0]["path"] == str(daemon.root.resolve())

    from urllib.parse import quote

    status, raw = _get(
        daemon.port, f"/api/v1/files?path={quote(str(daemon.root))}", cookie=cookie
    )
    assert status == 200
    assert [e["name"] for e in _body_json(raw)["entries"]] == ["hello.txt"]


def test_download_streams_the_bytes(daemon):
    cookie = _login(daemon, "alice", "fake-pw-a")
    from urllib.parse import quote

    status, raw = _get(
        daemon.port,
        f"/api/v1/files/download?path={quote(str(daemon.root / 'hello.txt'))}",
        cookie=cookie,
    )
    assert status == 200
    assert raw.endswith(b"hello world")
    assert b"attachment" in raw


def test_traversal_is_404_over_http(daemon):
    cookie = _login(daemon, "alice", "fake-pw-a")
    from urllib.parse import quote

    for target in ("/etc/passwd", str(daemon.root / ".." / "home")):
        status, raw = _get(
            daemon.port,
            f"/api/v1/files/download?path={quote(target)}",
            cookie=cookie,
        )
        assert status == 404, (target, raw[:200])


def test_one_member_cannot_read_anothers_personal_area(daemon):
    """D8: datasets and project areas are shared; personal scratch is not.
    The write half was scoped first; without this, bob could still
    *download* everything alice had uploaded."""
    alice = _login(daemon, "alice", "fake-pw-a")
    bob = _login(daemon, "bob", "fake-pw-b")
    target = daemon.root / "users" / "alice" / "private.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"alice private")

    # The personal namespace is navigable, but it is not an account/scratch
    # directory. A member sees only their own entry; an admin retains the
    # explicit all-users view.
    from urllib.parse import quote

    users_path = quote(str(daemon.root / "users"))
    status, raw = _get(daemon.port, f"/api/v1/files?path={users_path}", cookie=bob)
    assert status == 200
    assert _body_json(raw)["entries"] == []
    status, raw = _get(daemon.port, f"/api/v1/files?path={users_path}", cookie=alice)
    assert [entry["name"] for entry in _body_json(raw)["entries"]] == ["alice"]

    daemon.seed_user("root", "fake-pw-r", role="admin")
    root = _login(daemon, "root", "fake-pw-r")
    status, raw = _get(daemon.port, f"/api/v1/files?path={users_path}", cookie=root)
    assert [entry["name"] for entry in _body_json(raw)["entries"]] == ["alice"]

    status, _ = _get(daemon.port, f"/api/v1/files/download?path={target}", cookie=bob)
    assert status == 404, "bob downloaded alice's personal file"
    status, _ = _get(daemon.port, f"/api/v1/files?path={target.parent}", cookie=bob)
    assert status == 404, "bob listed alice's personal area"

    # alice reads her own; a shared file is readable by both
    status, _ = _get(daemon.port, f"/api/v1/files/download?path={target}", cookie=alice)
    assert status == 200
    shared = daemon.root / "reference.csv"
    shared.write_bytes(b"everyone's dataset")
    status, _ = _get(daemon.port, f"/api/v1/files/download?path={shared}", cookie=bob)
    assert status == 200, "shared space stopped being shared"


def test_guest_is_read_nothing_here(daemon):
    cookie = _login(daemon, "visitor", "fake-pw-v")
    status, raw = _get(daemon.port, "/api/v1/files", cookie=cookie)
    assert status == 403
    assert _body_json(raw).get("code") == "guest_readonly"
    status, _ = _get(
        daemon.port, "/api/v1/files/download?path=/etc/passwd", cookie=cookie
    )
    assert status == 403


def test_unauthenticated_files_access_is_401(daemon):
    status, _ = _get(daemon.port, "/api/v1/files")
    assert status == 401


def test_unconfigured_roots_shape(tmp_path):
    """No roots: the bare listing is an empty answer, anything addressed is 404.

    The workbench probes the bare listing on every load to decide whether to
    show Team files. A 404 there was a console error on every page load of
    every install without `OPENAI4S_DATA_ROOTS` -- noise that hides real
    errors. "There are no roots" is a successful answer to "which roots are
    there"; a request that names a path still cannot be served.
    """
    node = _TeamDaemon(tmp_path / "home2")
    node.seed_user("alice", "fake-pw-a")
    try:
        cookie = _login(node, "alice", "fake-pw-a")
        status, raw = _get(node.port, "/api/v1/files", cookie=cookie)
        assert status == 200, raw[:300]
        assert _body_json(raw) == {"roots": [], "configured": False}

        from urllib.parse import quote

        target = quote(str(tmp_path))
        status, raw = _get(node.port, f"/api/v1/files?path={target}", cookie=cookie)
        assert status == 404
        assert _body_json(raw).get("code") == "no_data_roots"
        status, raw = _get(
            node.port, f"/api/v1/files/download?path={target}", cookie=cookie
        )
        assert status == 404
        assert _body_json(raw).get("code") == "no_data_roots"
        # The upload route itself was removed with the input-surface cleanup.
        status, raw = _get(node.port, "/api/v1/files/upload", cookie=cookie)
        assert status == 404
    finally:
        node.close()


def test_single_user_listing_without_roots_is_empty_not_404(tmp_path):
    """The same probe on the default install: token auth, team mode off."""
    node = _TeamDaemon(tmp_path / "solo", team_mode=False)
    try:
        status, raw = _get(node.port, "/api/v1/files", token=node.token)
        assert status == 200, raw[:300]
        assert _body_json(raw) == {"roots": [], "configured": False}
    finally:
        node.close()


def test_single_user_listing_with_roots_still_lists_them(tmp_path):
    """Control: the file area is not a team-mode feature. Configured roots are
    listed with team mode off, so gating the probe on team mode would hide a
    working Team files surface from a single-user install."""
    root = tmp_path / "datasets"
    root.mkdir()
    node = _TeamDaemon(tmp_path / "solo-roots", team_mode=False, data_roots=[root])
    try:
        status, raw = _get(node.port, "/api/v1/files", token=node.token)
        assert status == 200, raw[:300]
        body = _body_json(raw)
        assert body["configured"] is True
        assert [r["path"] for r in body["roots"]] == [str(root.resolve())]
    finally:
        node.close()
