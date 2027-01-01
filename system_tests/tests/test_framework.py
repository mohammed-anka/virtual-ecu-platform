"""Framework behaviour itself: ITF-style target/capability/evidence.

Most tests here are offline (no ECU needed): they verify profile
resolution, capability gating, plan generation, DLT log filtering
and evidence writing.  One online test exercises the target role
factories and DLT capture against the real ECU.
"""

import json

import pytest

from framework.evidence import EvidenceRecorder, TestRecord
from framework.logs import DltLogCapture, filter_logs
from framework.targets import (
    PROFILES,
    CapabilityUnavailable,
    EcuTarget,
    TargetConfigError,
    resolve_target,
)

pytestmark = pytest.mark.framework
offline = pytest.mark.offline


@offline
def test_default_profile_is_external_fixed_ip():
    cfg = resolve_target(environ={})
    assert cfg.profile == "external"
    assert cfg.host == "172.28.0.10"
    assert cfg.lifecycle == "external"
    assert "diagnostics" in cfg.capabilities
    assert "lifecycle" not in cfg.capabilities


@offline
def test_profiles_offer_expected_capabilities():
    assert set(PROFILES) == {"external", "docker", "local", "remote"}
    for name in ("docker", "local"):
        cfg = resolve_target(name, environ={})
        assert "lifecycle" in cfg.capabilities
    local = resolve_target("local", environ={})
    assert local.host == "127.0.0.1"
    # No profile offers a shell or TLS: black-box, plain DoIP only.
    for cfg in PROFILES.values():
        assert not ({"exec", "ssh", "file_transfer", "tls"}
                    & set(cfg.capabilities))


@offline
def test_env_and_explicit_overrides_win_over_profile():
    env = {"ECU_TARGET": "local", "ECU_HOST": "10.0.0.9",
           "ECU_DIAG_PORT": "14000", "ECU_REQUIRE_NATIVE_APPS": "1"}
    cfg = resolve_target(environ=env)
    assert (cfg.profile, cfg.host, cfg.diag_port) == (
        "local", "10.0.0.9", 14000)
    assert cfg.require_native_apps is True
    cfg = resolve_target("external", environ=env, host="10.0.0.10")
    assert cfg.host == "10.0.0.10"  # explicit beats env


@offline
def test_remote_profile_requires_host():
    with pytest.raises(TargetConfigError, match="needs a host"):
        resolve_target("remote", environ={})
    cfg = resolve_target("remote", environ={"ECU_HOST": "192.168.1.50"})
    assert cfg.host == "192.168.1.50"


@offline
def test_invalid_profile_and_port_rejected_before_bring_up():
    with pytest.raises(TargetConfigError, match="unknown target"):
        resolve_target("qemu", environ={})
    with pytest.raises(TargetConfigError, match="out of range"):
        resolve_target(environ={}, diag_port=70000)


@offline
def test_capability_gating_and_plan():
    cfg = resolve_target(environ={})
    assert cfg.missing_capabilities(["diagnostics"]) == ()
    assert cfg.missing_capabilities(["lifecycle", "diagnostics"]) == (
        "lifecycle",)
    plan = cfg.plan()
    assert plan["profile"] == "external"
    assert plan["ports"]["diagnostics_doip_tcp_udp"] == 13400
    assert any("probe plain DoIP" in s for s in plan["steps"])
    json.dumps(plan)  # plan is evidence-safe JSON


@offline
def test_restart_without_lifecycle_capability_is_refused():
    target = EcuTarget(resolve_target(environ={}))
    with pytest.raises(CapabilityUnavailable, match="lifecycle"):
        target.restart()


@offline
def test_dlt_log_filter_and_capture_diff():
    records = [
        {"timestamp_s": 1.0, "context": "BOOT", "level": "INFO",
         "message": "booted"},
        {"timestamp_s": 2.0, "context": "DIAG", "level": "WARN",
         "message": "nrc sent"},
    ]
    assert filter_logs(records, context="DIAG") == [records[1]]
    assert filter_logs(records, contains="boot") == [records[0]]

    class FakeTarget:
        def __init__(self):
            self.calls = 0

        def dlt_logs(self):
            self.calls += 1
            return records if self.calls == 1 else records + [
                {"timestamp_s": 3.0, "context": "EMGR",
                 "level": "INFO", "message": "app restarted"}
            ]

    capture = DltLogCapture(FakeTarget()).start()
    captured = capture.stop()
    assert [r["message"] for r in captured] == ["app restarted"]
    assert capture.assert_contains("restarted")["context"] == "EMGR"


@offline
def test_evidence_levels_write_json_and_html(tmp_path):
    recorder = EvidenceRecorder(
        plan=resolve_target(environ={}).plan(), level="full")
    recorder.record(TestRecord(
        nodeid="tests/test_x.py::test_y", outcome="passed",
        duration_s=0.1, markers=["platform"],
        capabilities=["diagnostics"],
        properties={"test_type": "integration"},
    ))
    written = {p.name for p in recorder.write(tmp_path)}
    assert written == {
        "evidence.json", "evidence.html", "plan.json", "events.jsonl"}
    data = json.loads((tmp_path / "evidence.json").read_text())
    assert data["summary"]["passed"] == 1
    assert data["target_plan"]["profile"] == "external"
    assert "test_y" in (tmp_path / "evidence.html").read_text()

    none = EvidenceRecorder(plan={}, level="none")
    assert none.write(tmp_path / "none") == []


@offline
def test_cli_validate_and_plan(capsys):
    from framework.cli import main

    assert main(["validate", "--target", "local"]) == 0
    assert "valid" in capsys.readouterr().out
    assert main(["plan", "--target", "docker", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["lifecycle"] == "docker-compose"
    assert main(["validate", "--target", "remote"]) == 2


@pytest.mark.requires_capability("diagnostics", "dlt_logs")
@pytest.mark.test_properties(test_type="integration")
def test_target_roles_and_dlt_capture(target, dlt_capture, diag):
    """Online: roles come from the target; DLT capture sees the test."""
    assert target.config.host
    diag.tester_present()
    captured = dlt_capture.stop()
    # Capture is a diff over DID 0xF102; it may legitimately be
    # empty if the ring buffer already held these records, so only
    # the shape is asserted here (filtering is covered offline).
    assert isinstance(captured, list)
    assert target.dlt_logs(), "expected DLT records on the ECU"
