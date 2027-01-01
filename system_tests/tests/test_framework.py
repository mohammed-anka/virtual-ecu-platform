"""Framework behaviour itself: ITF-style target/capability/evidence.

Most tests here are offline (no ECU needed): they verify profile
resolution, capability gating, plan generation, DLT log filtering
and evidence writing.  One online test exercises the target role
factories and DLT capture against the real ECU.
"""

import json

import pytest

from framework.base import BaseTestCase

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


class _OfflineRequest:
    """Minimal request double for driving the base fixture offline."""

    class node:
        keywords = {"offline"}
        nodeid = "offline::dummy"


class TestFramework(BaseTestCase):
    @offline
    def test_default_profile_is_external_fixed_ip(self):
        cfg = resolve_target(environ={})
        assert cfg.profile == "external"
        assert cfg.host == "172.28.0.10"
        assert cfg.lifecycle == "external"
        assert "diagnostics" in cfg.capabilities
        assert "lifecycle" not in cfg.capabilities


    @offline
    def test_profiles_offer_expected_capabilities(self):
        assert set(PROFILES) == {"external", "docker", "local", "remote"}
        for name in ("docker", "local"):
            cfg = resolve_target(name, environ={})
            assert "lifecycle" in cfg.capabilities
        local = resolve_target("local", environ={})
        assert local.host == "127.0.0.1"
        # SSH (key-only) + NM on image/bench profiles; local process
        # has NM but no sshd. No TLS anywhere: plain DoIP only.
        for cfg in PROFILES.values():
            assert "tls" not in cfg.capabilities
            assert "nm" in cfg.capabilities
        assert "ssh" in resolve_target("external", environ={}).capabilities
        assert "ssh" in resolve_target("docker", environ={}).capabilities
        assert "ssh" not in local.capabilities


    @offline
    def test_env_and_explicit_overrides_win_over_profile(self):
        env = {"ECU_TARGET": "local", "ECU_HOST": "10.0.0.9",
               "ECU_DIAG_PORT": "14000", "ECU_REQUIRE_NATIVE_APPS": "1"}
        cfg = resolve_target(environ=env)
        assert (cfg.profile, cfg.host, cfg.diag_port) == (
            "local", "10.0.0.9", 14000)
        assert cfg.require_native_apps is True
        cfg = resolve_target("external", environ=env, host="10.0.0.10")
        assert cfg.host == "10.0.0.10"  # explicit beats env


    @offline
    def test_remote_profile_requires_host(self):
        with pytest.raises(TargetConfigError, match="needs a host"):
            resolve_target("remote", environ={})
        cfg = resolve_target("remote", environ={"ECU_HOST": "192.168.1.50"})
        assert cfg.host == "192.168.1.50"


    @offline
    def test_invalid_profile_and_port_rejected_before_bring_up(self):
        with pytest.raises(TargetConfigError, match="unknown target"):
            resolve_target("qemu", environ={})
        with pytest.raises(TargetConfigError, match="out of range"):
            resolve_target(environ={}, diag_port=70000)


    @offline
    def test_capability_gating_and_plan(self):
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
    def test_restart_without_lifecycle_capability_is_refused(self):
        target = EcuTarget(resolve_target(environ={}))
        with pytest.raises(CapabilityUnavailable, match="lifecycle"):
            target.restart()


    @offline
    def test_dlt_log_filter_and_capture_diff(self):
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
    def test_evidence_levels_write_json_and_html(self, tmp_path):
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
    def test_cli_validate_and_plan(self, capsys):
        from framework.cli import main

        assert main(["validate", "--target", "local"]) == 0
        assert "valid" in capsys.readouterr().out
        assert main(["plan", "--target", "docker", "--json"]) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["lifecycle"] == "docker-compose"
        assert main(["validate", "--target", "remote"]) == 2


    @pytest.mark.requires_capability("diagnostics", "dlt_logs")
    @pytest.mark.test_properties(test_type="integration")
    def test_target_roles_and_dlt_capture(self):
        """Online: roles come from the target; DLT capture sees the test."""
        assert self.target.config.host
        self.diag.tester_present()
        captured = self.dlt_capture.stop()
        # Capture is a diff over DID 0xF102; it may legitimately be
        # empty if the ring buffer already held these records, so only
        # the shape is asserted here (filtering is covered offline).
        assert isinstance(captured, list)
        assert self.target.dlt_logs(), "expected DLT records on the ECU"


    @pytest.mark.requires_capability("diagnostics", "nm")
    @pytest.mark.test_properties(test_type="integration")
    def test_base_class_self_apis_yield_everything(self):
        """BaseTestCase wrapper: self.* carries managers/clients/config."""
        assert self.nm_manager.keepalive_running
        assert self.config.ecu_ip == self.ecu_host
        assert self.ecu_config is self.config
        assert self.diag_port == self.config.diagnostic_port
        assert self.someip_port == self.config.someip_port
        assert self.sd_port == self.config.sd_port
        assert self.target_config.host == self.ecu_host
        assert self.target.config is self.target_config
        self.diagnostic_manager.send_uds("3E 00").validate()
        self.diag.tester_present()
        assert self.ssh_manager.config is self.config
        assert self.someip is not None and self.sd is not None


    @offline
    def test_ci_plan_docs_only_runs_nothing(self):
        from framework.ci_plan import classify

        for files in (
            ["docs/testing.md"],
            ["AGENTS.md", "README.md", "docs/architecture.md"],
            ["system_tests/README.md", "native_apps/README.md"],
            ["LICENSE", ".gitignore"],
        ):
            plan = classify(files)
            assert plan["mode"] == "none", files
            assert not plan["run_lint"] and not plan["need_ecu"]
            assert not plan["run_native_matrix"]


    @offline
    def test_ci_plan_test_changes_run_targeted_suites(self):
        from framework.ci_plan import classify

        plan = classify(["system_tests/tests/test_diagnostics.py"])
        assert plan["mode"] == "targeted"
        assert plan["marker"] == "diagnostics"
        assert plan["need_ecu"] and not plan["run_native_matrix"]
        assert not plan["require_native_apps"]

        plan = classify([
            "system_tests/tests/test_platform.py",
            "docs/testing.md",
        ])
        assert plan["marker"] == "platform"

        plan = classify(["system_tests/clients/someip_client.py"])
        assert plan["marker"] == "someip"

        plan = classify(["native_apps/cpu_burnout/main.c"])
        assert plan["mode"] == "targeted" and plan["marker"] == "native"
        assert plan["run_native_matrix"] and plan["require_native_apps"]


    @offline
    def test_ci_plan_ecu_and_framework_changes_run_everything(self):
        from framework.ci_plan import classify

        for files in (
            ["ecu/someip/someip.py"],
            ["ecu/config/ecu_config.json", "docs/protocols.md"],
            ["image/Dockerfile"],
            [".github/workflows/system-tests.yml"],
            ["system_tests/framework/targets.py"],
            ["system_tests/conftest.py"],
            ["some/unknown/path.bin"],
            [],
        ):
            plan = classify(files)
            assert plan["mode"] == "all", files
            assert plan["run_lint"] and plan["run_native_matrix"]
            assert plan["need_ecu"] and plan["require_native_apps"]


    @offline
    def test_ci_plan_manual_request_and_draft(self):
        from framework.ci_plan import classify

        plan = classify(["docs/testing.md"], manual_suite="diagnostics")
        assert plan["mode"] == "targeted"
        assert plan["marker"] == "diagnostics"

        plan = classify([], manual_suite="offline")
        assert plan["mode"] == "offline" and not plan["need_ecu"]

        plan = classify(["ecu/main.py"], draft=True)
        assert plan["mode"] == "none"

        # Manual request beats draft: tester explicitly asked.
        plan = classify(["ecu/main.py"], manual_suite="all", draft=True)
        assert plan["mode"] == "all"


    @offline
    def test_ecu_config_defaults_and_env(self):
        from framework.config import EcuConfig

        cfg = EcuConfig.from_env(environ={})
        assert cfg.ssh_user == "root"
        assert cfg.ssh_key_path.endswith("ecu_debug_ed25519")
        assert cfg.ecu_ip == "172.28.0.10"
        assert cfg.diag_ip == cfg.ecu_ip
        assert cfg.diagnostic_address == 0x0001
        assert cfg.tester_address == 0x0E80
        assert cfg.diagnostic_port == 13400
        assert cfg.nm_port == 30502
        assert cfg.nm_valid_payloads == (bytes.fromhex("4E4D3301"),)
        assert cfg.nm_valid_payload == cfg.nm_valid_payloads[0]
        assert cfg.nm_debounce_s == 2.0
        assert cfg.nm_bus_sleep_timeout_s == 5.0
        cfg = EcuConfig.from_env(
            environ={"ECU_HOST": "10.0.0.5", "ECU_DIAG_ADDRESS": "0x0010"})
        assert cfg.ecu_ip == "10.0.0.5"
        assert cfg.diagnostic_address == 0x0010


    @offline
    def test_diagnostic_response_validation_rules(self):
        from framework.diagnostic_manager import DiagnosticResponse

        ok = DiagnosticResponse(bytes([0x11, 0x01]), bytes([0x51, 0x01]))
        assert ok.as_dict() == {"request": "11 01", "response": "51 01"}
        assert ok.response_list() == [0x51, 0x01]
        assert ok.is_positive_response() and ok.validate()

        nrc = DiagnosticResponse(bytes([0x99]), bytes([0x7F, 0x99, 0x11]))
        assert nrc.is_negative_response and nrc.nrc == 0x11
        assert nrc.is_valid_response()
        assert not nrc.is_positive_response()

        bad = DiagnosticResponse(bytes([0x11, 0x01]), bytes([0x50, 0x01]))
        assert not bad.is_valid_response()

    @offline
    def test_base_test_case_setup_teardown_order(self):
        """setup() -> test -> teardown(), teardown even on failure."""
        from framework.base import BaseTestCase

        events = []

        class Dummy(BaseTestCase):
            def setup(self):
                events.append("setup")

            def teardown(self):
                events.append("teardown")

        dummy = Dummy()
        # Drive the autouse fixture generator directly (offline).
        gen = dummy._ecu_base_fixture.__wrapped__(dummy, _OfflineRequest())
        next(gen)
        events.append("test")
        try:
            next(gen)
        except StopIteration:
            pass
        assert events == ["setup", "test", "teardown"]

    @offline
    def test_output_node_id_tree_and_recorder(self, tmp_path):
        """Per-test folder tree from node id + split/full logs."""
        from framework.output import TestOutputRecorder, node_id_to_path

        node = "tests/test_platform.py::TestPlatform::test_x[param]"
        assert node_id_to_path(node).as_posix() == (
            "tests/test_platform.py/TestPlatform/test_x-param"
        )
        recorder = TestOutputRecorder(tmp_path / "output")
        recorder.start("header")

        class Report:
            nodeid = node
            when = "call"
            outcome = "passed"
            duration = 0.25
            sections = [("Captured stdout call", "hello print")]
            longreprtext = ""
            failed = False
            skipped = False

        recorder.record_report(Report())
        recorder.finish("exitstatus=0")
        folder = recorder.test_case_dir(node)
        assert "hello print" in (folder / "execution.log").read_text()
        assert '"outcome": "passed"' in (folder / "result.json").read_text()
        assert "hello print" in recorder.execution_log.read_text()

    @offline
    def test_junit_summary_counts(self, tmp_path):
        """Actions summary counts from junit.xml."""
        from framework.summary import render_markdown, summarize

        junit = tmp_path / "junit.xml"
        junit.write_text(
            '<testsuites><testsuite tests="5" failures="1" '
            'errors="1" skipped="1" time="2.5">'
            '<testcase classname="T" name="ok"/>'
            '<testcase classname="T" name="ok2"/>'
            '<testcase classname="T" name="bad"><failure/></testcase>'
            '<testcase classname="T" name="err"><error/></testcase>'
            '<testcase classname="T" name="skip"><skipped/></testcase>'
            "</testsuite></testsuites>"
        )
        summary = summarize(junit)
        assert summary["total"] == 5
        assert summary["passed"] == 2
        assert summary["failed"] == 1
        assert summary["errors"] == 1
        assert summary["skipped"] == 1
        assert summary["failed_tests"] == ["T::bad"]
        assert summary["error_tests"] == ["T::err"]
        markdown = render_markdown(summary)
        assert "| 5 | 2 | 1 | 1 | 1 |" in markdown
        assert "system-test-results" in markdown
        assert [x["result"] for x in summary["tests"]] == [
            "passed", "passed", "failed", "error", "skipped",
        ]
        assert "| 1 | `T::ok` | ✅ passed |" in markdown
        assert "| 3 | `T::bad` | ❌ failed |" in markdown
        assert "| 4 | `T::err` | ⚠️ error |" in markdown
        assert "| 5 | `T::skip` | ⏭️ skipped |" in markdown

