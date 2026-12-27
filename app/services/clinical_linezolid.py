"""One bundled, fixed demonstration. Never dispatch on upload name or model text."""

import hashlib
import json
from pathlib import Path

from app.services.clinical_catalog import bundle_path, paper

PAPER_ID = "linezolid-ltr-demo"
DEFAULT_OPTIONS = {"compare": True, "follow": True}
_MANIFEST_SHA256 = "c86854e5d1328cd52558ec64ef71d822c5e5105e0075a31f6619d4b63e346ee9"
_GUIDE_VALUES = {"当前方案": 342, "备选方案": 228, "随访复评": 216}


def selected(meta):
    return meta.get("sourceType") == "example" and meta.get("paperId") == PAPER_ID


def department_allowed(item, meta, target):
    # Existing v1 surgery jobs can keep their department, never move back to it.
    keep_legacy = (meta.get("paperVersion") == "1" and meta.get("departmentId") == "surgery"
                   and target == "surgery")
    return bool(item and (target in item["departmentIds"] or keep_legacy))


def valid_options(value):
    return (isinstance(value, dict) and value.keys() == DEFAULT_OPTIONS.keys()
            and all(type(flag) is bool for flag in value.values()))


def _checked_bytes(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("预置材料摘要不一致，请核对论文和演示包版本")
    return raw


def candidate(job, meta):
    """Read only the pinned, versioned bundle and the server's copy of the paper."""
    item = paper(PAPER_ID)
    options = meta.get("demoOptions", DEFAULT_OPTIONS)
    if not (job.mode == "paper" and selected(meta) and item and item.get("demoOnly") is True
            and meta.get("paperVersion") == item.get("version") == "1"
            and department_allowed(item, meta, meta.get("departmentId")) and valid_options(options)):
        raise ValueError("预置论文来源、版本、科室或场景不一致")
    result = json.loads(_checked_bytes(bundle_path(item, "preset.json"), _MANIFEST_SHA256))
    if not (meta.get("paperSha256") == item["sha256"] == result["paperSha256"]
            and result["paperId"] == PAPER_ID and result["paperVersion"] == item["version"]):
        raise ValueError("预置论文与演示包版本不一致")
    _checked_bytes(Path(job.reference_path), result["paperSha256"])
    code = _checked_bytes(bundle_path(item, "linezolid_demo.py"), result["sourceSha256"])
    scenarios = ["当前方案"]
    if options["compare"]:
        scenarios.append("备选方案")
    if options["follow"]:
        scenarios.append("随访复评")
    result["model_name"] = job.name
    result["generated_code"] = code.decode("utf-8")
    result["algorithm_spec"]["inputs"][0]["options"] = scenarios
    result["model_summary"]["usage_scenarios"] = scenarios
    result["reproduction"]["provenance"] = {
        "paper_sha256": result["paperSha256"], "guide_url": result["guideUrl"],
        "guide_sha256": result["guideSha256"], "clinical_review": "not_performed",
    }
    return result


def verify_demo(result, folder):
    """Use the normal restricted runner for each enabled scenario, including the smoke case."""
    from app.services.clinical_reproduction import verify_candidate

    scenarios = result["algorithm_spec"]["inputs"][0]["options"]
    for scenario in scenarios:
        check = result if scenario == "当前方案" else {
            **result, "smoke_input": {"scenario": scenario}, "reproduction": {},
        }
        actual = verify_candidate(check, folder)
        if not (actual.get("demoOnly") is True and actual.get("scenario") == scenario
                and actual.get("unit") == "mg·h/L" and actual.get("auc_ss_24h") == _GUIDE_VALUES[scenario]):
            raise ValueError(f"{scenario}回放结果与指南示例不符")
    result["reproduction"]["verification"]["checkedScenarios"] = scenarios


def publication_source(job, meta, result):
    """Rebind the saved code and its spec to the server's validated selection."""
    expected = candidate(job, meta)
    scenarios = expected["algorithm_spec"]["inputs"][0]["options"]
    reproduction = result.get("reproduction") or {}
    if (any(result.get(k) != v for k, v in expected.items() if k != "reproduction")
            or reproduction.get("mode") != "preset_demo" or reproduction.get("status") != "runtime_checked"
            or (reproduction.get("verification") or {}).get("checkedScenarios") != scenarios):
        raise ValueError("预置演示与验证记录不一致，请重新生成")
    source = {k: expected[k] for k in (
        "paperId", "paperVersion", "demoOnly", "doi", "guideUrl", "paperSha256", "guideSha256", "sourceSha256",
    )}
    return {**source, "artifactVersion": 1, "scenarios": scenarios}
