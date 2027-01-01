"""SSH access to the ECU: key-only root via Paramiko SshManager."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.ssh,
    pytest.mark.requires_capability("ssh"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestSshExecuteReportsExitStatus(BaseTestCase):
    def test_ssh_execute_reports_exit_status(self):
        result = self.ssh_manager.execute("echo ecu-ssh-ok; exit 3")
        assert result.exit_status == 3
        assert "ecu-ssh-ok" in result.stdout
        assert not result.ok
