"""Jobs of the library (the web research of a painting): the reserved scope `library`, its own folder, one at a time, found after a restart."""
import json
import threading

import pytest

from bti.longjob import LIBRARY_PID, Busy, LongJobManager, Part
from bti.longjob.config import ServerConfig
from bti.longjob.fakes import FakeProbes
from bti.longjob.heavy import HeavySlot


@pytest.fixture
def lib(tmp_path):
    return tmp_path / "library" / "research" / "_jobs"


def make(tmp_path, lib):
    (tmp_path / "projects" / "p1").mkdir(parents=True, exist_ok=True)
    m = LongJobManager(HeavySlot(ServerConfig(), probes=FakeProbes()), projects_root=tmp_path / "projects", cancel_grace=2.0)
    m.configure(library_dir=lib)
    return m


def test_a_library_job_runs_in_its_own_folder_and_is_found_by_id(tmp_path, lib):
    m = make(tmp_path, lib)
    job = m.start("research", LIBRARY_PID, m.library_dir(), [Part(key="a", title="A", run=lambda ctx: {"ok": 1})], {"research_id": "r1"})
    rec = m.wait(job, 10)
    assert rec["state"] == "done" and rec["meta"]["research_id"] == "r1"
    assert (lib / "cache" / "longjobs" / f"{job['id']}.json").is_file()
    assert not (tmp_path / "projects" / LIBRARY_PID).exists()
    assert [r["id"] for r in m.for_project(LIBRARY_PID)] == [job["id"]]
    assert m._project_dir(LIBRARY_PID) == lib


def test_one_research_at_a_time_and_cancel(tmp_path, lib):
    m = make(tmp_path, lib)
    go = threading.Event()

    def slow(ctx):
        while not ctx.cancelled() and not go.is_set():
            go.wait(0.02)
    job = m.start("research", LIBRARY_PID, m.library_dir(), [Part(key="a", title="A", run=slow)], {})
    with pytest.raises(Busy):
        m.start("research", LIBRARY_PID, m.library_dir(), [Part(key="a", title="A", run=lambda ctx: None)], {})
    # a project's job of the same kind is another scope
    other = m.start("research", "p1", tmp_path / "projects" / "p1", [Part(key="a", title="A", run=lambda ctx: None)], {})
    assert m.wait(other, 10)["state"] == "done"
    assert m.cancel(job)
    assert m.wait(job, 10)["state"] == "cancelled"


def test_after_a_restart_a_running_library_job_reads_as_interrupted(tmp_path, lib):
    d = lib / "cache" / "longjobs"
    d.mkdir(parents=True)
    rec = {"id": "0123456789abcdef", "kind": "research", "pid": LIBRARY_PID, "state": "running", "parts": [{"key": "a", "state": "running"}]}
    (d / "0123456789abcdef.json").write_text(json.dumps(rec))
    m = make(tmp_path, lib)                  # a new process: nothing in memory
    got = m.get("0123456789abcdef")
    assert got["state"] == "interrupted" and got["error_code"] == "interrupted"
    assert json.loads((d / "0123456789abcdef.json").read_text())["state"] == "interrupted"
    assert m.for_project(LIBRARY_PID)[0]["state"] == "interrupted"


def test_the_longjob_routes_serve_the_library_scope(tmp_path, lib):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from bti.longjob.api import make_router
    m = make(tmp_path, lib)
    job = m.start("research", LIBRARY_PID, m.library_dir(), [Part(key="a", title="A", run=lambda ctx: None)], {})
    m.wait(job, 10)
    app = FastAPI()
    app.include_router(make_router(m))
    c = TestClient(app)
    assert c.get(f"/api/longjobs/{job['id']}").json()["pid"] == LIBRARY_PID
    assert c.get(f"/api/projects/{LIBRARY_PID}/longjobs").json()["items"][0]["id"] == job["id"]


def test_parallel_library_jobs_list_and_recover_individually(tmp_path, lib):
    from bti.longjob.manager import jobs_dir
    from shutil import copytree

    m = make(tmp_path, lib)
    release = threading.Event()
    jobs = []
    try:
        for n in range(3):
            jobs.append(m.start("research", LIBRARY_PID, m.library_dir(),
                                [Part(key="a", title="A", run=lambda ctx: release.wait(10) and None)],
                                {"run": str(n)}, parallel=3))
        with pytest.raises(Busy):
            m.start("research", LIBRARY_PID, m.library_dir(), [Part(key="a", title="A", run=lambda ctx: None)], parallel=3)
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from bti.longjob.api import make_router
        app = FastAPI()
        app.include_router(make_router(m))
        c = TestClient(app)
        rows = c.get("/api/projects/library/longjobs?kind=research").json()["items"]
        assert {r["id"] for r in rows} == {j["id"] for j in jobs}
        for n, job in enumerate(jobs):
            assert m.active(LIBRARY_PID, "research", meta={"run": str(n)})["id"] == job["id"]
            assert json.loads((jobs_dir(lib) / f"{job['id']}.json").read_text())["state"] in ("queued", "running")
        new_lib = tmp_path / "restart"
        copytree(jobs_dir(lib), jobs_dir(new_lib))
        restarted = make(tmp_path, new_lib)
        assert {r["state"] for r in restarted.for_project(LIBRARY_PID)} == {"interrupted"}
        assert len(restarted.for_project(LIBRARY_PID)) == 3
    finally:
        release.set()
        for job in jobs:
            m.wait(job, 5)
