"""SSH access to the ECU: key-only root via Paramiko SshManager."""

import pytest

pytestmark = [
    pytest.mark.ssh,
    pytest.mark.requires_capability("ssh"),
    pytest.mark.test_properties(test_type="integration"),
]


def test_ssh_execute_command_as_root(ssh_manager, ecu_config):
    assert ecu_config.ssh_user == "root"
    result = ssh_manager.execute("whoami && uname -s")
    assert result.ok, result.as_dict()
    assert result.stdout.splitlines()[0].strip() == "root"
    assert "Linux" in result.stdout


def test_ssh_execute_reports_exit_status(ssh_manager):
    result = ssh_manager.execute("echo ecu-ssh-ok; exit 3")
    assert result.exit_status == 3
    assert "ecu-ssh-ok" in result.stdout
    assert not result.ok


def test_ssh_password_authentication_is_rejected(ecu_config):
    """Only the debug key is accepted; passwords must not work."""
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    with pytest.raises(paramiko.AuthenticationException):
        client.connect(
            hostname=ecu_config.ecu_ip,
            port=ecu_config.ssh_port,
            username=ecu_config.ssh_user,
            password="root",
            look_for_keys=False,
            allow_agent=False,
            timeout=5,
        )
    client.close()
