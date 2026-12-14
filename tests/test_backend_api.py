"""Проверка прав через HTTP без реальных токенов, сети и БД."""

import asyncio
from contextlib import asynccontextmanager
from secrets import token_urlsafe

import pytest

pytest.importorskip("fastapi")
from httpx import ASGITransport, AsyncClient

from school_backend.analysis import Catalog
from school_backend.api import create_app
from school_backend.auth import ACCOUNTS, load_principals
from school_backend.jobs import Limits
from school_backend.repository import MemoryRepository
from school_backend.runners import ControlledRunner
from school_backend.service import JobService


@pytest.fixture
def accounts():
    return {account.user_id: token_urlsafe() for account in ACCOUNTS.values()}


def headers(accounts, user="student-001", key=None):
    value = {"Authorization": f"Bearer {accounts[user]}"}
    if key is not None:
        value["Idempotency-Key"] = key
    return value


@asynccontextmanager
async def client(service, accounts):
    principals = {accounts[account.user_id]: account for account in ACCOUNTS.values()}
    app = create_app(service, principals)
    async with asyncio.timeout(10), app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
            yield api


@pytest.fixture
def service(data_dir):
    return JobService(MemoryRepository(), Catalog.load(data_dir), Limits(1, 1, 5), ControlledRunner())


def test_auth_configuration(monkeypatch, accounts, data_dir):
    for name in ACCOUNTS:
        monkeypatch.delenv(name, raising=False)
    missing = data_dir / "missing.env"
    with pytest.raises(ValueError):
        load_principals(missing)
    for name, account in ACCOUNTS.items():
        monkeypatch.setenv(name, accounts[account.user_id])
    assert len(load_principals(missing)) == 4
    monkeypatch.setenv("TEACHER_1_TOKEN", accounts["student-001"])
    with pytest.raises(ValueError):
        load_principals(missing)


@pytest.mark.asyncio
async def test_auth_and_submission(service, accounts, raw_submission):
    async with client(service, accounts) as api:
        post = "/submissions"
        for auth in ({}, {"Authorization": "Bearer " + token_urlsafe()}):
            res = await api.post(post, json=raw_submission, headers=auth)
            assert res.status_code == 401 and res.headers["WWW-Authenticate"] == "Bearer"
        for user in ("student-002", "teacher-001"):
            res = await api.post(post, json=raw_submission, headers=headers(accounts, user))
            assert res.status_code == 403
        me = headers(accounts)
        assert (await api.post(post, json=raw_submission, headers=me)).status_code == 201
        assert (await api.post(post, json=raw_submission, headers=me)).status_code == 200
        other = {**raw_submission, "student_id": "student-002"}
        assert (await api.post(post, json=other, headers=headers(accounts, "student-002"))).status_code == 404
        assert (await api.post(post, json={**raw_submission, "text": "изменено"}, headers=me)).status_code == 409
        for changes in ({"unexpected": 1}, {"submitted_at": "bad"}, {"code": "\x00"}):
            result = await api.post(post, json={**raw_submission, **changes}, headers=me)
            assert result.status_code == 422 and raw_submission["code"] not in result.text


@pytest.mark.asyncio
async def test_permissions_for_jobs_and_reports(service, accounts, raw_submission):
    service.runner.release.set()
    async with client(service, accounts) as api:
        me = headers(accounts, key="request")
        path = "/submissions/" + raw_submission["submission_id"]
        await api.post("/submissions", json=raw_submission, headers=me)
        payload = {"analyzer_id": "length"}
        result = await api.post(path + "/analysis", json=payload, headers=me)
        assert result.status_code == 202
        assert "idempotency_key" not in result.json() and "requested_by" not in result.json()
        job = "/jobs/" + result.json()["job_id"]
        await service.wait_idle()
        for user in ("student-001", "teacher-001"):
            auth = headers(accounts, user)
            assert (await api.get(job, headers=auth)).json()["status"] == "succeeded"
            reports = (await api.get(path + "/reports", headers=auth)).json()
            assert len(reports) == 1 and reports[0]["analyzer_id"] == "length"
        for user in ("student-002", "teacher-002"):
            auth = headers(accounts, user, "foreign")
            for method, url, missing, body in (
                ("GET", job, "/jobs/missing", None),
                ("POST", job + "/cancel", "/jobs/missing/cancel", None),
                ("GET", path + "/reports", "/submissions/missing/reports", None),
                ("POST", path + "/analysis", "/submissions/missing/analysis", payload),
            ):
                hidden = await api.request(method, url, headers=auth, json=body)
                unknown = await api.request(method, missing, headers=auth, json=body)
                assert hidden.status_code == unknown.status_code == 404
                assert hidden.json() == unknown.json()
        assert (await api.post(job + "/cancel", headers=me)).status_code == 409


@pytest.mark.asyncio
async def test_backpressure_keys_and_cancellation(service, accounts, raw_submission):
    async with client(service, accounts) as api:
        path = "/submissions/" + raw_submission["submission_id"] + "/analysis"
        await api.post("/submissions", json=raw_submission, headers=headers(accounts))

        async def enqueue(key, user="student-001", analyzer="length"):
            return await api.post(path, headers=headers(accounts, user, key), json={"analyzer_id": analyzer})

        assert (await enqueue(None)).status_code == 422
        assert (await enqueue("bad", analyzer="unknown")).status_code == 422
        first = (await enqueue("same")).json()
        await service.runner.started.get()
        second = (await enqueue("same", "teacher-001")).json()
        assert second["job_id"] != first["job_id"] and second["attempt_no"] == 2
        assert (await enqueue("same")).json()["job_id"] == first["job_id"]
        assert (await enqueue("same", analyzer="template")).status_code == 409
        assert (await enqueue("later")).status_code == 429
        for job in (second, first):
            path_cancel = "/jobs/" + job["job_id"] + "/cancel"
            for _ in range(2):
                result = await api.post(path_cancel, headers=headers(accounts, "teacher-001"))
                assert result.status_code == 200 and result.json()["status"] == "cancelled"
        assert (await enqueue("later")).status_code == 202
