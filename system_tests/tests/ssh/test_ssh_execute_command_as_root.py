"""SSH access to the ECU: key-only root via Paramiko SshManager."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.ssh,
    pytest.mark.requires_capability("ssh"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestSshExecuteCommandAsRoot(BaseTestCase):
    def test_ssh_execute_command_as_root(self):
        assert self.ecu_config.ssh_user == "root"
        result = self.ssh_manager.execute("whoami && uname -s")
        assert result.ok, result.as_dict()
        assert result.stdout.splitlines()[0].strip() == "root"
        assert "Linux" in result.stdout
