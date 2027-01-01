"""SSH manager API (Paramiko) for the virtual ECU.

SSH access to the ECU is key-only: user ``root``, the repository
debug key, password authentication disabled on the ECU.  This
manager never sends a password; it authenticates with the
configured private key only.

    with SshManager(config) as ssh:
        result = ssh.execute("uname -a")
        assert result.exit_status == 0
        print(result.stdout)

The debug key is for the virtual ECU on a trusted network only;
never ship it in a production image (INCLUDE_SSH_DEBUG=0).
"""

from __future__ import annotations

from dataclasses import dataclass

from framework.config import EcuConfig


@dataclass(frozen=True)
class SshResult:
    command: str
    exit_status: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_status == 0

    def as_dict(self) -> dict:
        return {
            "command": self.command,
            "exit_status": self.exit_status,
            "stdout": self.stdout,
            "stderr": self.stderr,
        }


class SshManager:
    """Paramiko-based SSH execution against the ECU (key-only)."""

    def __init__(self, config: EcuConfig | None = None) -> None:
        self.config = config or EcuConfig.from_env()
        self._client = None

    def connect(self) -> "SshManager":
        import paramiko

        client = paramiko.SSHClient()
        # Virtual ECU host keys are generated per container; this is
        # a debug target on a trusted network, accept-new policy.
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=self.config.ecu_ip,
            port=self.config.ssh_port,
            username=self.config.ssh_user,
            key_filename=self.config.ssh_key_path,
            password=None,
            look_for_keys=False,
            allow_agent=False,
            timeout=self.config.timeout_s,
            banner_timeout=self.config.timeout_s,
            auth_timeout=self.config.timeout_s,
        )
        self._client = client
        return self

    def execute(self, command: str,
                timeout: float | None = None) -> SshResult:
        if self._client is None:
            self.connect()
        _stdin, stdout, stderr = self._client.exec_command(
            command, timeout=timeout or self.config.timeout_s
        )
        exit_status = stdout.channel.recv_exit_status()
        return SshResult(
            command=command,
            exit_status=exit_status,
            stdout=stdout.read().decode("utf-8", "replace"),
            stderr=stderr.read().decode("utf-8", "replace"),
        )

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> "SshManager":
        return self.connect()

    def __exit__(self, *exc) -> None:
        self.close()
