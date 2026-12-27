"""Offline HTTP/worker regressions. Stub the Docker process, never import a candidate."""
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.api.namespaces import clinical_creation_ns as routes
from app.extensions import db
from app.models.clinical_creation_job import ClinicalCreationJob
from app.services import clinical_algorithm, clinical_catalog, clinical_linezolid
from .test_clinical_creation import auth, creation_client


JOBS = "/api/clinical-creation/jobs"
DEMO = {"mode": "paper", "departmentId": "liver-transplant", "paperId": "linezolid-ltr-demo", "paperVersion": "1"}
CODE_HASH = "d559892749e2fa5767d93b478389a1ec0a49e4f0df580b3d91aca17326f212f3"
VALUES = {"当前方案": 342, "备选方案": 228, "随访复评": 216}


@pytest.fixture
def runs(monkeypatch):
    calls = []

    def docker(cmd, **kwargs):
        assert cmd[:2] == ["docker", "run"] and cmd[cmd.index("--network") + 1] == "none"
        payload = json.loads(kwargs["input"])
        assert hashlib.sha256(payload["code"].encode()).hexdigest() == CODE_HASH
        scenario = payload["inputs"]["scenario"]
        calls.append(scenario)
        output = {"scenario": scenario, "auc_ss_24h": VALUES[scenario], "unit": "mg·h/L", "demoOnly": True}
        return SimpleNamespace(returncode=0, stdout=json.dumps(output), stderr="")

    def unexpected(*args, **kwargs):
        pytest.fail("A catalog demo must never contact the Agent or download materials")

    monkeypatch.setattr(clinical_algorithm, "subprocess", SimpleNamespace(run=docker))
    monkeypatch.setattr(routes.requests, "post", unexpected)
    monkeypatch.setattr(routes.requests, "get", unexpected)
    return calls


def create(client, payload=DEMO):
    response = client.post(JOBS, headers=auth(), json=payload)
    assert response.status_code == 201, response.get_json()
    return JOBS + "/" + response.get_json()["job"]["id"]


def generate(client, path, monkeypatch):
    # Run the worker synchronously after the same POST that a browser would send.
    launches = []
    with monkeypatch.context() as patch:
        patch.setattr(routes.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: launches.append(kw)))
        response = client.post(path + "/generate", headers=auth(), json={"generated_code": "untrusted"})
        assert response.status_code == 202, response.get_json()
    worker, = launches
    worker["target"](*worker["args"])
    db.session.remove()
    return client.get(path, headers=auth()).get_json()["job"]


@pytest.mark.parametrize("compare,follow", [(True, True), (False, True), (True, False), (False, False)])
def test_preset_owner_flow(creation_client, monkeypatch, runs, compare, follow):
    client, _ = creation_client
    path = create(client)
    assert client.get(path, headers=auth("other")).status_code == 404
    initial = client.get(path, headers=auth()).get_json()["job"]
    assert initial["intake"]["catalog"]["demoOptions"] == {"compare": True, "follow": True}
    options = {"compare": compare, "follow": follow}
    patch = {"demoOptions": options, "departmentId": "general", "name": "演示名称",
             "notes": "演示备注", "generated_code": "untrusted"}
    assert client.patch(path, headers=auth(), json=patch).status_code == 200
    job = generate(client, path, monkeypatch)
    assert job["status"] == "completed", job["error"]
    assert job["notes"] == patch["notes"] and job["departmentId"] == "general"
    result = job["result"]
    scenarios = ["当前方案"] + ["备选方案"] * compare + ["随访复评"] * follow
    assert runs == scenarios
    assert result["demoOnly"] is True and result["reproduction"]["mode"] == "preset_demo"
    assert result["reproduction"]["verification"]["clinical_validation"] == "not_performed"
    assert result["reproduction"]["verification"]["checkedScenarios"] == scenarios
    assert result["algorithm_spec"]["inputs"][0]["options"] == scenarios
    assert client.patch(path, headers=auth(), json=patch).get_json()["job"]["status"] == "completed"
    published = client.post(path + "/publish", headers=auth())
    assert published.status_code == 200, published.get_json()
    service_id = published.get_json()["job"]["serviceId"]
    service = "/api/services/" + service_id
    assert runs == scenarios + ["当前方案"]
    assert client.post(path + "/publish", headers=auth()).get_json()["job"]["serviceId"] == service_id
    assert client.get(service + "/algorithm-artifact", headers=auth("other")).status_code == 404
    artifact = client.get(service + "/algorithm-artifact", headers=auth()).get_json()["artifact"]
    marker = artifact["source"]["presetDemo"]
    card = json.loads(artifact["source"]["companyIntroduce"].split(":", 1)[1])
    assert card["demoOnly"] is True and card["reviewStatus"] == "pending"
    assert card["population"] == "使用利奈唑胺的成人肝移植受者"
    assert card["departmentIds"] == ["general"] and "给药记录" in card["inputs"]
    assert card["output"] == "稳态 24 小时药物暴露量（AUCss,24h）"
    assert card["horizon"] and card["task"] and marker["doi"] in card["references"]
    assert artifact["status"] == "ready" and not artifact["publicTrialEnabled"]
    assert artifact["version"] == marker["artifactVersion"] == 1
    assert artifact["codeSha256"] == marker["sourceSha256"] == CODE_HASH
    assert marker["paperId"] == DEMO["paperId"] and marker["paperVersion"] == "1"
    assert marker["demoOnly"] is True and marker["scenarios"] == scenarios
    assert artifact["spec"]["inputs"][0]["options"] == scenarios
    assert client.get(service + "/scenario-generated-code", headers=auth("other")).status_code == 403
    code = client.get(service + "/scenario-generated-code", headers=auth()).data
    assert code == result["generated_code"].encode()
    assert client.get("/api/services/clinical-catalog/" + service_id).status_code == 404
    for name in [*VALUES, "未知"]:
        response = client.post(service + "/algorithm-run", headers=auth(),
                               json={"version": 1, "inputs": {"scenario": name}, "units": {}})
        if name in scenarios:
            assert response.get_json()["result"]["auc_ss_24h"] == VALUES[name]
        else:
            assert response.status_code == 400
    assert runs == scenarios + ["当前方案"] + scenarios
    reconfigured = client.post(service + "/clinical-artifact/configure", headers=auth(), json={
        "spec": artifact["spec"], "smokeInput": artifact["smokeInput"], "expectedVersion": 1,
    }).get_json()["artifact"]
    assert reconfigured["version"] != reconfigured["source"]["presetDemo"]["artifactVersion"]


def test_only_known_options_and_departments(creation_client, monkeypatch, runs):
    client, _ = creation_client
    assert client.post(JOBS, headers=auth(), json={**DEMO, "departmentId": "surgery"}).status_code == 400
    path = create(client)
    for patch in [{"departmentId": "surgery"}, {"departmentId": "cardiology"}, {"demoOptions": {"compare": 1, "follow": False}},
                  {"demoOptions": {"compare": False}}, {"demoOptions": {"compare": True, "follow": True, "code": "x"}}]:
        assert client.patch(path, headers=auth(), json=patch).status_code == 400
    assert generate(client, path, monkeypatch)["status"] == "completed"
    changed = client.patch(path, headers=auth(), json={"demoOptions": {"compare": False, "follow": True}})
    assert changed.get_json()["job"]["status"] == "draft"
    assert client.post(path + "/publish", headers=auth()).status_code == 409


@pytest.mark.parametrize("target,specialty", [("surgery", "外科"), ("liver-transplant", "肝移植科")])
def test_legacy_surgery_job_can_stay_or_move_once(creation_client, monkeypatch, runs, target, specialty):
    client, _ = creation_client
    # Create a pre-change job against the old catalog in the isolated test DB.
    legacy = clinical_catalog.paper(DEMO["paperId"])
    with monkeypatch.context() as patch:
        patch.setattr(routes, "paper", lambda _: {**legacy, "departmentIds": ["surgery", "general"]})
        path = create(client, {**DEMO, "departmentId": "surgery"})
    assert client.get(path, headers=auth()).get_json()["job"]["departmentId"] == "surgery"
    assert generate(client, path, monkeypatch)["status"] == "completed"
    updated = client.patch(path, headers=auth(), json={"departmentId": target}).get_json()["job"]
    assert updated["departmentId"] == target and updated["status"] == "completed"
    if target != "surgery":
        assert client.patch(path, headers=auth(), json={"departmentId": "surgery"}).status_code == 400
    response = client.post(path + "/publish", headers=auth())
    assert response.status_code == 200, response.get_json()
    service_id = response.get_json()["job"]["serviceId"]
    artifact = client.get(f"/api/services/{service_id}/algorithm-artifact", headers=auth()).get_json()["artifact"]
    card = json.loads(artifact["source"]["companyIntroduce"].split(":", 1)[1])
    assert card["departmentIds"] == [target] and card["specialty"] == specialty


@pytest.mark.parametrize("changed", ["pdf", "version", "hash", "package", "code", "scenario"])
def test_invalid_bundle_or_verification_cannot_publish(creation_client, monkeypatch, runs, tmp_path, changed):
    client, _ = creation_client
    path = create(client)
    job = db.session.get(ClinicalCreationJob, path.split("/")[-1])
    if changed == "pdf":
        Path(job.reference_path).write_bytes(b"%PDF-invalid")
    elif changed in {"version", "hash"}:
        intake = json.loads(job.intake_json)
        intake["catalog"]["paperVersion" if changed == "version" else "paperSha256"] = "wrong"
        job.intake_json = json.dumps(intake)
        db.session.commit()
    elif changed in {"package", "code"}:
        broken = tmp_path / ("preset.json" if changed == "package" else "linezolid_demo.py")
        broken.write_bytes(b"bad")
        monkeypatch.setattr(clinical_linezolid, "bundle_path",
                            lambda p, n: broken if n == broken.name else clinical_catalog.bundle_path(p, n))
    else:
        monkeypatch.setitem(VALUES, "随访复评", -1)
    assert generate(client, path, monkeypatch)["status"] == "needs_review"
    assert client.post(path + "/publish", headers=auth()).status_code == 409
    assert runs == (list(VALUES) if changed == "scenario" else [])


def test_changed_code_after_check_cannot_publish(creation_client, monkeypatch, runs):
    client, _ = creation_client
    path = create(client)
    completed = generate(client, path, monkeypatch)
    assert completed["status"] == "completed"
    job = db.session.get(ClinicalCreationJob, completed["id"])
    result = json.loads(job.result_json)
    result["generated_code"] += "\n# edited"
    job.result_json = json.dumps(result)
    db.session.commit()
    assert client.post(path + "/publish", headers=auth()).status_code == 409


@pytest.mark.parametrize("action", ["replace", "new", "other"])
def test_same_name_or_pdf_never_promotes_to_preset(creation_client, monkeypatch, runs, action):
    client, _ = creation_client
    same_name = clinical_catalog.paper(DEMO["paperId"])["modelName"]
    if action == "other":
        path = create(client, {**DEMO, "paperId": "abc2sph", "departmentId": "respiratory"})
    else:
        path = create(client, DEMO if action == "replace" else {"mode": "paper"})
        pdf = clinical_catalog.bundle_path(clinical_catalog.paper(DEMO["paperId"]), "paper.pdf").read_bytes()
        uploaded = client.post(path + "/reference", headers=auth(), data={"file": (io.BytesIO(pdf), "linezolid-ltr-demo.pdf")})
        assert uploaded.get_json()["job"]["intake"]["catalog"]["sourceType"] == "paper"
    client.patch(path, headers=auth(), json={"name": same_name, "description": "ordinary model",
                                           "demoOptions": {"compare": True, "follow": True}})
    calls = []

    def ordinary_agent(url, **kwargs):
        calls.append(url)
        raise RuntimeError("offline normal Agent path reached")

    monkeypatch.setattr(routes.requests, "post", ordinary_agent)
    job = generate(client, path, monkeypatch)
    assert len(calls) == 1 and calls[0].endswith("/api/agent/aml_auto_generate")
    assert job["status"] == "failed" and "offline normal Agent" in job["error"]
    assert not runs


def test_upload_cannot_set_preset_identity(creation_client):
    client, _ = creation_client
    response = client.post("/api/services/scenario-generated/upload", headers=auth(), data={
        "file": (io.BytesIO(b"def main_process(scenario): return scenario\n"), "linezolid_demo.py"),
        "name": "利奈唑胺个体暴露评估工具", "domain": "health",
        "source": json.dumps({"presetDemo": {**DEMO, "demoOnly": True}}),
    })
    assert response.status_code == 201, response.get_json()
    service = "/api/services/" + response.get_json()["service"]["id"]
    artifact = client.get(service + "/algorithm-artifact", headers=auth()).get_json()["artifact"]
    assert "presetDemo" not in artifact["source"]


def test_expired_local_trial_can_retry_without_clobbering_newer_state(creation_client, monkeypatch, runs):
    client, _ = creation_client
    path = create(client)
    job_id = path.split("/")[-1]
    job = db.session.get(ClinicalCreationJob, job_id)
    job.status, job.run_id, job.heartbeat_at = "running", "old", 1
    db.session.commit()
    # A fresh heartbeat arrives between the polling SELECT and conditional UPDATE.
    stale = SimpleNamespace(heartbeat_at=job.heartbeat_at, updated_at=job.updated_at)
    job.heartbeat_at = routes._now()
    db.session.commit()
    assert not routes._update_running_demo(job_id, "old", observed=stale, status="interrupted")
    assert client.get(path, headers=auth()).get_json()["job"]["status"] == "running"
    job = db.session.get(ClinicalCreationJob, job_id)
    job.heartbeat_at = 1
    db.session.commit()
    assert client.get(path, headers=auth()).get_json()["job"]["status"] == "interrupted"
    assert not routes._update_running_demo(job_id, "old", status="completed")
    assert generate(client, path, monkeypatch)["status"] == "completed"
    current = db.session.get(ClinicalCreationJob, job_id)
    assert current.run_id != "old"
    assert not routes._update_running_demo(job_id, current.run_id, observed=stale, status="interrupted")
    assert client.get(path, headers=auth()).get_json()["job"]["status"] == "completed"
