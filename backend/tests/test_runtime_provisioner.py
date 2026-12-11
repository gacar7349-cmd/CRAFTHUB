import json
import subprocess

import pytest

from backend.app.runtime.provisioner import (
    ProvisionerError,
    GATEWAY_NETWORK,
    GVisorProvisioner,
    RUNTIME_NETWORK,
    SandboxPolicy,
    build_gateway_command,
    build_openvscode_command,
    build_sandbox_command,
    make_container_name,
    make_gateway_name,
)


def test_sandbox_command_has_required_isolation_flags() -> None:
    container = make_container_name(42)
    command = build_sandbox_command(42, container, SandboxPolicy())
    assert "--runtime=runsc" in command
    assert "--network=none" in command
    assert "--read-only" in command
    assert "--cap-drop=ALL" in command
    assert "--security-opt=no-new-privileges:true" in command
    assert "--user" in command
    assert "65532:65532" in command
    assert "--privileged" not in command
    assert "/var/run/docker.sock" not in command
    assert "--pid=host" not in command
    assert "--network=host" not in command


def test_provisioner_rejects_untrusted_image_and_policy() -> None:
    container = make_container_name(1)
    with pytest.raises(ProvisionerError):
        build_sandbox_command(1, container, SandboxPolicy(), image="ubuntu:latest")
    with pytest.raises(ProvisionerError):
        SandboxPolicy.from_workspace({"resource_policy": {"memory_mb": 64}})


def test_provisioner_names_are_scoped_and_validated() -> None:
    container = make_container_name(7)
    assert container.startswith("crafthub-ws-7-")
    with pytest.raises(ProvisionerError):
        build_sandbox_command(7, "anything", SandboxPolicy())


def test_openvscode_command_is_token_protected_and_private() -> None:
    command = build_openvscode_command(8, make_container_name(8), SandboxPolicy(), "token-012345678901234567890123456789")
    assert "crafthub-openvscode:python3" in command
    assert "--connection-token" in command[-1]
    assert "/workspace-gateway/8" in command[-1]
    assert "--without-connection-token" not in command
    assert "crafthub-runtime" in command
    assert "127.0.0.1::3000" not in command
    assert "--network=host" not in command
    assert "--privileged" not in command
    with pytest.raises(ProvisionerError):
        build_openvscode_command(8, make_container_name(8), SandboxPolicy(), "short")


def test_gateway_command_is_scoped_and_has_no_direct_ide_publish() -> None:
    ide = make_container_name(9)
    gateway = make_gateway_name(9)
    command = build_gateway_command(9, gateway, ide)
    assert "caddy:2-alpine" in command
    assert "crafthub-gateway" in command
    assert "127.0.0.1::8080" in command
    assert f"http://{ide}:3000" in command
    assert "--read-only" in command
    assert "--cap-drop=ALL" in command
    with pytest.raises(ProvisionerError):
        build_gateway_command(9, "gateway", ide)
    with pytest.raises(ProvisionerError):
        build_gateway_command(9, gateway, "ide")


def test_existing_runtime_network_must_be_owned_and_have_expected_isolation() -> None:
    class ExistingNetworkProvisioner(GVisorProvisioner):
        def _run(self, args, *, check=True):
            return subprocess.CompletedProcess(args, 0, json.dumps([{"Labels": {"crafthub.managed": "false"}, "Internal": False}]), "")

    provisioner = ExistingNetworkProvisioner()
    with pytest.raises(ProvisionerError, match="gehört nicht sicher"):
        provisioner._ensure_network(RUNTIME_NETWORK, internal=True)
    with pytest.raises(ProvisionerError, match="gehört nicht sicher"):
        provisioner._ensure_network(GATEWAY_NETWORK, internal=False)
