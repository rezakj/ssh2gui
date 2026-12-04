"""Open an SSH session with Paramiko."""

from __future__ import annotations

import paramiko


def create_ssh_client(
    host,
    username,
    password,
    port,
    key_filename=None,
    host_key_policy=None,
):
    """Connect and return an SSHClient.

    When a private key file is set, ``password`` is the key passphrase.
    Otherwise it is the server password. An empty password tries the SSH
    agent and keys in ~/.ssh.
    """
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(
        host_key_policy or paramiko.RejectPolicy()
    )

    connect_kwargs = {
        "hostname": host,
        "port": int(port),
        "username": username,
        "allow_agent": True,
        "look_for_keys": True,
        "timeout": 30,
        "banner_timeout": 30,
        "auth_timeout": 30,
    }

    if key_filename:
        connect_kwargs["key_filename"] = key_filename

        if password:
            connect_kwargs["passphrase"] = password
    elif password:
        connect_kwargs["password"] = password

    client.connect(**connect_kwargs)

    transport = client.get_transport()

    if transport is not None:
        transport.set_keepalive(20)

    return client
