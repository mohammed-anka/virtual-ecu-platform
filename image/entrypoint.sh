#!/usr/bin/env bash
# Start key-only SSH debugging access (if built in), then the ECU.
set -e
if [ "${ECU_SSH_DEBUG:-1}" = "1" ] && [ -x /usr/sbin/sshd ]; then
  mkdir -p /run/sshd /root/.ssh
  chmod 700 /root/.ssh
  cp /opt/ecu/ssh/ecu_debug_ed25519.pub /root/.ssh/authorized_keys
  chmod 600 /root/.ssh/authorized_keys
  ssh-keygen -A >/dev/null 2>&1 || true
  /usr/sbin/sshd -f /opt/ecu/ssh/sshd_config
  echo "SSH debugging access: root@<ecu> key-only (password auth disabled)"
fi
exec runuser -u ecu -- python3 -m ecu.main
