import os, tempfile, time
os.environ["PS_OUTPUT_DIR"] = tempfile.mkdtemp()
os.environ["PS_API_KEY"] = "secret"
os.environ["PS_MAX_LIMIT"] = "30"
os.environ["PS_MIN_DELAY"] = "0.7"

from fastapi.testclient import TestClient
from ps_service import jobs, main
from ps_service.models import JobRequest

H = {"X-API-Key": "secret"}
PINS = [{"pin_id": str(i), "pin_url": "u", "title": f"t{i}", "image_url": f"https://i.pinimg.com/736x/{i}.jpg",
         "width": 736, "height": 900, "is_video": False, "local_file": "", "image_variants": {"a": "b"}} for i in range(1, 6)]
client = TestClient(main.app)


def fake_search(session, q, limit, delay=1, save_cb=None, batch_size=10, jitter=.5):
    return PINS[:limit]


def setup_function(_):
    jobs.build_session = lambda proxy_pool=None: object()
    jobs.search_pins = fake_search


def test_auth_and_health():
    assert client.get("/v1/health").status_code == 200
    assert client.get("/v1/config").status_code == 401
    assert client.get("/v1/config", headers=H).json()["caps"]["max_limit"] == 30
    assert client.get("/v1/config", headers={"Authorization": "Bearer secret"}).status_code == 200


def test_sync_job_and_clamping():
    r = client.post("/v1/jobs?wait=10", headers=H, json={"mode": "search", "target": "cats", "limit": 999, "delay": 0})
    assert r.status_code == 202
    j = r.json()
    assert j["status"] == "finished", j
    assert j["options"]["limit"] == 30 and j["options"]["delay"] == 0.7
    res = client.get(f"/v1/jobs/{j['job_id']}/result", headers=H).json()
    assert res["total"] == 5 and "image_variants" not in res["pins"][0]
    full = client.get(f"/v1/jobs/{j['job_id']}/result?compact=false&limit=2", headers=H).json()
    assert len(full["pins"]) == 2 and "image_variants" in full["pins"][0]
    assert "pins" not in client.get(f"/v1/jobs/{j['job_id']}", headers=H).json()
    assert (main.manager().out_dir / f"search-cats.json").exists()


def test_dedup():
    # fresh ids: earlier tests already wrote pins 1-5 to disk, which dedup (by design) treats as seen
    jobs.search_pins = lambda *a, **k: [{**p, "pin_id": "9" + p["pin_id"], "image_url": p["image_url"].replace("736x", "dd")} for p in PINS]
    body = {"mode": "search", "target": "dogs", "dedup": True}
    a = client.post("/v1/jobs?wait=10", headers=H, json=body).json()
    b = client.post("/v1/jobs?wait=10", headers=H, json=body).json()
    assert a["pins_collected"] == 5
    assert b["pins_collected"] == 0 and b["duplicates_skipped"] == 5


def test_cancel_and_error_and_unknown():
    def slow(session, q, limit, delay=1, save_cb=None, batch_size=10, jitter=.5):
        for _ in range(100):
            time.sleep(0.05); save_cb([])
        return []
    jobs.search_pins = slow
    j = client.post("/v1/jobs", headers=H, json={"mode": "search", "target": "x"}).json()
    time.sleep(0.2)
    assert client.post(f"/v1/jobs/{j['job_id']}/cancel", headers=H).json()["cancelled"] is True
    assert client.get(f"/v1/jobs/{j['job_id']}?wait=5", headers=H).json()["status"] == "cancelled"
    jobs.search_pins = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    e = client.post("/v1/jobs?wait=5", headers=H, json={"mode": "search", "target": "x"}).json()
    assert e["status"] == "error" and "boom" in e["error"]
    assert client.get("/v1/jobs/nope", headers=H).status_code == 404
    assert client.post("/v1/jobs", headers=H, json={"mode": "bogus", "target": "x"}).status_code == 422


def test_request_proxy_blocked_by_default():
    o = jobs.effective_options(JobRequest(mode="search", target="x", proxy="http://evil:1"), main.SETTINGS)
    assert o["proxies"] == 0


def test_persisted_job_survives_restart():
    j = client.post("/v1/jobs?wait=10", headers=H, json={"mode": "search", "target": "persist"}).json()
    main.manager().jobs.clear()
    assert client.get(f"/v1/jobs/{j['job_id']}/result", headers=H).json()["total"] == 5


def test_image_traversal():
    assert client.get("/v1/images/..%2F..%2Fetc%2Fpasswd", headers=H).status_code == 404


def test_empty_result_warns():
    jobs.search_pins = lambda *a, **k: []
    j = client.post("/v1/jobs?wait=5", headers=H, json={"mode": "search", "target": "none"}).json()
    assert j["status"] == "finished" and "No pins returned" in j["warnings"][0]
