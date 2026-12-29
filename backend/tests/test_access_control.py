"""
Access control regression tests: images and jobs are private to their owner.

Before the fix, GET /api/images/{id}, /thumbnail and /preview served any file
without a login even with REQUIRE_LOGIN=true, and most routes that load an
image or a job by identifier did not check who owned it.

Run:  pytest backend/tests/test_access_control.py -v
"""
import asyncio
import io
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models import Image, Job, JobStatus, Project, User
from app.services.queue_service import queue_service

SECRET = b"private-bytes-of-alice"

# Routes that are meant to answer without a login. Anything added here has to be
# free of user data.
PUBLIC = {
    ("GET", "/"),
    ("GET", "/health"),
    ("GET", "/health/config"),
    ("GET", "/health/ready"),
    ("GET", "/api/operations/available"),
    ("GET", "/api/operations/ai-capabilities"),
    ("GET", "/api/operations/ai-status"),
    ("POST", "/api/operations/preview-command"),
    ("GET", "/api/queue/stats"),
    ("GET", "/api/settings/"),
    ("PUT", "/api/settings/"),
    ("POST", "/api/settings/reset"),
}


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """Alice and Bob, one image/job/project of Alice, one ownerless image/job."""
    for name in ("upload_dir", "processed_dir", "temp_dir"):
        (tmp_path / name).mkdir()
        monkeypatch.setattr(settings, name, str(tmp_path / name))
    monkeypatch.setattr(settings, "require_login", True)
    monkeypatch.setattr(queue_service, "get_job_status", lambda job_id: None)
    monkeypatch.setattr(queue_service, "cancel_job", lambda job_id: True)
    monkeypatch.setattr(queue_service, "enqueue", lambda *a, **k: None)

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    session = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db():
        async with session() as s:
            yield s

    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)

    def file(name):
        path = tmp_path / "upload_dir" / name
        path.write_bytes(SECRET)
        return str(path)

    def image(name, user_id):
        return Image(
            user_id=user_id, original_filename=name, stored_filename=name,
            file_path=file(name), thumbnail_path=file(f"thumb_{name}"),
            mime_type="image/png", file_size=len(SECRET), image_metadata={},
        )

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session() as s:
            alice, bob = User(email="alice@example.com"), User(email="bob@example.com")
            s.add_all([alice, bob])
            await s.flush()
            own, bobs, orphan = image("a.png", alice.id), image("b.png", bob.id), image("o.png", None)
            project = Project(name="Alice", user_id=alice.id)
            jobs = [
                Job(job_id=f"job_{n}", user_id=uid, operation="x",
                    status=JobStatus.COMPLETED, output_files=[file(f"out_{n}.png")])
                for n, uid in (("alice", alice.id), ("orphan", None))
            ]
            s.add_all([own, bobs, orphan, project, *jobs])
            await s.commit()
            return SimpleNamespace(
                alice=create_access_token({"sub": str(alice.id)}),
                bob=create_access_token({"sub": str(bob.id)}),
                image=own.id, bobs_image=bobs.id, orphan=orphan.id, project=project.id,
            )

    w = asyncio.run(seed())

    async def _request(method, url, token, **kw):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            return await c.request(method, url, headers=headers, **kw)

    def call(method, url, token=None, **kw):
        return asyncio.run(_request(method, url, token, **kw))

    async def _rows(model):
        async with session() as s:
            return (await s.execute(select(model).order_by(model.id))).scalars().all()

    w.call = call
    w.rows = lambda model: asyncio.run(_rows(model))
    yield w
    asyncio.run(engine.dispose())


def image_routes(image_id):
    """Every route that takes an existing image by number."""
    ops = [{"operation": "grayscale", "params": {}}]
    return [
        ("GET", f"/api/images/{image_id}", None),
        ("GET", f"/api/images/{image_id}/thumbnail", None),
        ("GET", f"/api/images/{image_id}/preview", None),
        ("GET", f"/api/images/{image_id}/info", None),
        ("PATCH", f"/api/images/{image_id}/rename", {"new_name": "x.png"}),
        ("POST", "/api/images/download-zip", [image_id]),
        ("POST", "/api/images/move-to-project", {"image_ids": [image_id]}),
        ("DELETE", f"/api/images/{image_id}", None),
        ("POST", "/api/operations/process", {"image_ids": [image_id], "operations": ops}),
        ("POST", "/api/operations/raw", {"image_ids": [image_id], "command": "{input} {output}"}),
        ("POST", "/api/operations/live-preview", {"image_id": image_id, "operations": []}),
        ("POST", "/api/operations/remove-background", {"image_ids": [image_id]}),
        ("POST", "/api/operations/remove-background-single", {"image_id": image_id}),
        ("POST", "/api/operations/remove-background-sync", {"image_id": image_id}),
        ("POST", "/api/operations/upscale", {"image_id": image_id}),
        ("POST", "/api/operations/process-sync", {"image_id": image_id, "operations": ops}),
        ("POST", "/api/operations/download-direct", {"image_id": image_id, "operations": ops}),
    ]


JOB_ROUTES = [
    ("GET", ""), ("GET", "/download"), ("GET", "/files/0"),
    ("POST", "/cancel"), ("DELETE", ""),
]


@pytest.fixture()
def ai_available(monkeypatch):
    """Let the AI routes get as far as loading the image."""
    from app.services.ai_service import ai_service

    async def yes():
        return True

    monkeypatch.setattr(ai_service, "is_available", yes)


def test_every_route_needs_a_login_unless_listed_as_public(world):
    """Also covers routes added later: they fail here until they enforce a login."""
    open_routes = []
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api/auth/"):
            continue  # signing in has to work without being signed in
        for method in methods:
            key = (method.upper(), path)
            if key in PUBLIC:
                continue
            url = path
            for param in ("image_id", "project_id", "job_id", "index"):
                url = url.replace("{%s}" % param, "1")
            if world.call(key[0], url).status_code not in (401, 403):
                open_routes.append(key)
    assert open_routes == []


def test_stranger_gets_404_for_every_image_route(world, ai_available):
    for method, url, body in image_routes(world.image):
        r = world.call(method, url, world.bob, json=body)
        assert r.status_code == 404, (method, url, r.status_code, r.text)
        assert SECRET not in r.content

    assert [i.original_filename for i in world.rows(Image)] == ["a.png", "b.png", "o.png"]
    assert len(world.rows(Job)) == 2  # nothing was queued


def test_owner_keeps_access(world):
    for suffix in ("", "/thumbnail", "/preview"):
        r = world.call("GET", f"/api/images/{world.image}{suffix}", world.alice)
        assert (r.status_code, r.content) == (200, SECRET)
        assert r.headers["cache-control"] == "private, no-cache"
    assert world.call("GET", f"/api/images/{world.image}/info", world.alice).status_code == 200
    assert world.call("GET", "/api/queue/jobs/job_alice/download", world.alice).content == SECRET
    assert world.call("DELETE", f"/api/images/{world.image}", world.alice).status_code == 200


def test_zip_and_batch_leave_out_foreign_images(world):
    ids = [world.image, world.bobs_image]
    r = world.call("POST", "/api/images/download-zip", world.bob, json=ids)
    assert zipfile.ZipFile(io.BytesIO(r.content)).namelist() == ["b.png"]

    r = world.call("POST", "/api/operations/process", world.bob,
                   json={"image_ids": ids, "operations": []})
    assert r.status_code == 200
    assert world.rows(Job)[-1].input_files == [world.bobs_image]


def test_stranger_gets_404_for_every_job_route(world):
    for method, suffix in JOB_ROUTES:
        r = world.call(method, f"/api/queue/jobs/job_alice{suffix}", world.bob)
        assert r.status_code == 404, (method, suffix)
    assert len(world.rows(Job)) == 2


def test_images_cannot_be_moved_into_a_foreign_project(world):
    r = world.call("POST", "/api/images/move-to-project", world.bob,
                   json={"image_ids": [world.bobs_image], "project_id": world.project})
    assert r.status_code == 404


def test_ownerless_images_are_hidden_while_login_is_required(world):
    assert world.call("GET", f"/api/images/{world.orphan}", world.bob).status_code == 404


def test_open_mode_shares_only_ownerless_records(world, monkeypatch, ai_available):
    monkeypatch.setattr(settings, "require_login", False)

    for method, url, body in image_routes(world.image):
        assert world.call(method, url, json=body).status_code == 404, (method, url)
    for method, suffix in JOB_ROUTES:
        assert world.call(method, f"/api/queue/jobs/job_alice{suffix}").status_code == 404

    for token in (None, world.bob):
        assert world.call("GET", f"/api/images/{world.orphan}", token).content == SECRET
    assert world.call("GET", "/api/queue/jobs/job_orphan/download").content == SECRET
    assert world.call("DELETE", f"/api/images/{world.orphan}").status_code == 200
