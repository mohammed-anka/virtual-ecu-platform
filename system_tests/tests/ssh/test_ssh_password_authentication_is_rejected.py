"""SSH access to the ECU: key-only root via Paramiko SshManager."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.ssh,
    pytest.mark.requires_capability("ssh"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestSshPasswordAuthenticationIsRejected(BaseTestCase):
    def test_ssh_password_authentication_is_rejected(self):
        """Only the debug key is accepted; passwords must not work."""
        import paramiko

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        with pytest.raises(paramiko.AuthenticationException):
            client.connect(
                hostname=self.ecu_config.ecu_ip,
                port=self.ecu_config.ssh_port,
                username=self.ecu_config.ssh_user,
                password="root",
                look_for_keys=False,
                allow_agent=False,
                timeout=5,
            )
        client.close()
