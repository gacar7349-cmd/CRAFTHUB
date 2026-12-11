"""Safe gVisor sandbox provisioning primitives.

The pilot provisioner owns only containers created with CraftHub labels.
It never accepts an arbitrary image, command, mount, network, or Docker flag
from a user workspace.
"""

from __future__ import annotations

import re
import secrets
import subprocess
import json
from dataclasses import dataclass
from typing import Sequence


class ProvisionerError(RuntimeError):
    pass


# Dieses Image wird lokal aus ``backend/runtime/Dockerfile.openvscode`` gebaut.
# Das Original-OpenVSCode-Image enthält die IDE, aber keine Python-Laufzeit.
# ``python`` muss in einem Python/FULL_STACK-Workspace direkt verfügbar sein.
OPENVSCODE_IMAGE = "crafthub-openvscode:python3"
CADDY_IMAGE = "caddy:2-alpine"
RUNTIME_NETWORK = "crafthub-runtime"
GATEWAY_NETWORK = "crafthub-gateway"


@dataclass(frozen=True)
class SandboxPolicy:
    cpu_cores: int = 1
    memory_mb: int = 512
    max_processes: int = 64
    storage_mb: int = 2048

    @classmethod
    def from_workspace(cls, workspace: dict) -> "SandboxPolicy":
        raw = workspace.get("resource_policy") or {}
        if not isinstance(raw, dict):
            raise ProvisionerError("Workspace-Ressourcenrichtlinie ist ungültig.")
        try:
            cpu = int(raw.get("cpu_cores", 1))
            memory = int(raw.get("memory_mb", 512))
            processes = int(raw.get("max_processes", 64))
            storage = int(raw.get("storage_mb", 2048))
        except (TypeError, ValueError) as exc:
            raise ProvisionerError("Workspace-Ressourcenrichtlinie enthält ungültige Werte.") from exc
        if not 1 <= cpu <= 4 or not 256 <= memory <= 8192 or not 1 <= processes <= 128 or not 512 <= storage <= 32768:
            raise ProvisionerError("Workspace-Ressourcenrichtlinie liegt außerhalb der sicheren Grenzen.")
        return cls(cpu_cores=cpu, memory_mb=memory, max_processes=processes, storage_mb=storage)


@dataclass(frozen=True)
class SandboxHandle:
    workspace_id: int
    container_name: str
    container_id: str
    policy: SandboxPolicy
    internal_url: str | None = None
    gateway_container_name: str | None = None


def _safe_workspace_id(workspace_id: int) -> int:
    if not isinstance(workspace_id, int) or workspace_id < 1:
        raise ProvisionerError("Workspace-ID ist ungültig.")
    return workspace_id


def make_container_name(workspace_id: int) -> str:
    workspace_id = _safe_workspace_id(workspace_id)
    suffix = secrets.token_hex(6)
    return f"crafthub-ws-{workspace_id}-{suffix}"


def make_gateway_name(workspace_id: int) -> str:
    workspace_id = _safe_workspace_id(workspace_id)
    suffix = secrets.token_hex(6)
    return f"crafthub-gw-{workspace_id}-{suffix}"


def build_sandbox_command(workspace_id: int, container_name: str, policy: SandboxPolicy, image: str = "alpine:3.20") -> list[str]:
    _safe_workspace_id(workspace_id)
    if not re.fullmatch(r"crafthub-ws-[0-9]+-[a-f0-9]{12}", container_name):
        raise ProvisionerError("Container-Name ist nicht vom Provisioner erzeugt.")
    if image != "alpine:3.20":
        raise ProvisionerError("Nur das geprüfte Sandbox-Basisimage ist erlaubt.")
    return [
        "docker", "run", "--detach", "--rm",
        "--runtime=runsc",
        "--name", container_name,
        "--label", "crafthub.managed=true",
        "--label", f"crafthub.workspace_id={workspace_id}",
        "--network=none",
        "--cpus", str(policy.cpu_cores),
        "--memory", f"{policy.memory_mb}m",
        "--pids-limit", str(policy.max_processes),
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--user", "65532:65532",
        "--tmpfs", f"/workspace:rw,nosuid,nodev,noexec,size={policy.storage_mb}m",
        "--workdir", "/workspace",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev",
        image,
        "sh", "-c", "while :; do sleep 60; done",
    ]


def build_openvscode_command(workspace_id: int, container_name: str, policy: SandboxPolicy, connection_token: str) -> list[str]:
    _safe_workspace_id(workspace_id)
    if not re.fullmatch(r"crafthub-ws-[0-9]+-[a-f0-9]{12}", container_name):
        raise ProvisionerError("Container-Name ist nicht vom Provisioner erzeugt.")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{32,256}", connection_token):
        raise ProvisionerError("OpenVSCode-Token ist ungültig.")
    return [
        "docker", "run", "--detach", "--rm",
        "--runtime=runsc",
        "--name", container_name,
        "--label", "crafthub.managed=true",
        "--label", f"crafthub.workspace_id={workspace_id}",
        "--label", "crafthub.kind=openvscode",
        "--network", RUNTIME_NETWORK,
        "--cpus", str(policy.cpu_cores),
        "--memory", f"{policy.memory_mb}m",
        "--pids-limit", str(policy.max_processes),
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--user", "1000:1000",
        "--env", f"OPENVSCODE_CONNECTION_TOKEN={connection_token}",
        "--tmpfs", f"/home/workspace:rw,nosuid,nodev,noexec,size={policy.storage_mb}m",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev",
        "--entrypoint", "/bin/sh",
        OPENVSCODE_IMAGE,
        "-c",
        f"exec /home/.openvscode-server/bin/openvscode-server --host 0.0.0.0 --port 3000 --server-base-path /workspace-gateway/{workspace_id} --connection-token \"$OPENVSCODE_CONNECTION_TOKEN\" --accept-server-license-terms --telemetry-level off --user-data-dir /tmp/openvscode-user --extensions-dir /tmp/openvscode-extensions",
    ]


def build_gateway_command(workspace_id: int, gateway_name: str, ide_container_name: str) -> list[str]:
    _safe_workspace_id(workspace_id)
    if not re.fullmatch(r"crafthub-gw-[0-9]+-[a-f0-9]{12}", gateway_name):
        raise ProvisionerError("Gateway-Name ist nicht vom Provisioner erzeugt.")
    if not re.fullmatch(r"crafthub-ws-[0-9]+-[a-f0-9]{12}", ide_container_name):
        raise ProvisionerError("IDE-Containername ist nicht vom Provisioner erzeugt.")
    return [
        "docker", "create", "--name", gateway_name,
        "--label", "crafthub.managed=true",
        "--label", f"crafthub.workspace_id={workspace_id}",
        "--label", "crafthub.kind=workspace-gateway",
        "--network", GATEWAY_NETWORK,
        "--publish", "127.0.0.1::8080",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev",
        CADDY_IMAGE,
        "caddy", "reverse-proxy", "--from", ":8080", "--to", f"http://{ide_container_name}:3000",
    ]


class GVisorProvisioner:
    def __init__(self, *, docker_binary: str = "docker"):
        self.docker_binary = docker_binary

    def _run(self, args: Sequence[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        command = [self.docker_binary, *args]
        try:
            result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProvisionerError("Docker-Runtime ist nicht erreichbar.") from exc
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout or "unbekannter Docker-Fehler").strip()
            raise ProvisionerError(f"Sandbox konnte nicht verwaltet werden: {detail[:500]}")
        return result

    def provision(self, workspace: dict) -> SandboxHandle:
        workspace_id = _safe_workspace_id(workspace.get("id"))
        policy = SandboxPolicy.from_workspace(workspace)
        container_name = make_container_name(workspace_id)
        try:
            command = build_sandbox_command(workspace_id, container_name, policy)
            result = self._run(command[1:])
            container_id = result.stdout.strip()
            if not container_id:
                raise ProvisionerError("Docker lieferte keine Container-ID.")
        except Exception:
            self.remove_owned_resources(container_name)
            raise
        return SandboxHandle(workspace_id, container_name, container_id, policy)

    def _ensure_runtime_network(self) -> None:
        self._ensure_network(RUNTIME_NETWORK, internal=True)
        self._ensure_network(GATEWAY_NETWORK, internal=False)

    def _ensure_network(self, network: str, *, internal: bool) -> None:
        inspected = self._run(["network", "inspect", network], check=False)
        if inspected.returncode == 0:
            try:
                records = json.loads(inspected.stdout)
                details = records[0]
                labels = details.get("Labels") or {}
            except (TypeError, ValueError, IndexError, KeyError) as exc:
                raise ProvisionerError(f"Docker-Netzwerk {network} konnte nicht sicher geprüft werden.") from exc
            if labels.get("crafthub.managed") != "true" or bool(details.get("Internal")) != internal:
                raise ProvisionerError(f"Docker-Netzwerk {network} gehört nicht sicher zu CraftHub.")
            return
        args = ["network", "create", "--label", "crafthub.managed=true"]
        if internal:
            args.append("--internal")
        args.append(network)
        self._run(args)

    def provision_openvscode(self, workspace: dict) -> SandboxHandle:
        workspace_id = _safe_workspace_id(workspace.get("id"))
        policy = SandboxPolicy.from_workspace(workspace)
        self._ensure_runtime_network()
        container_name = make_container_name(workspace_id)
        gateway_name = make_gateway_name(workspace_id)
        connection_token = secrets.token_urlsafe(48)
        try:
            command = build_openvscode_command(workspace_id, container_name, policy, connection_token)
            result = self._run(command[1:])
            container_id = result.stdout.strip()
            if not container_id:
                raise ProvisionerError("Docker lieferte keine OpenVSCode-Container-ID.")
            gateway_create = build_gateway_command(workspace_id, gateway_name, container_name)
            gateway_result = self._run(gateway_create[1:])
            if not gateway_result.stdout.strip():
                raise ProvisionerError("Docker lieferte keine Gateway-Container-ID.")
            self._run(["network", "connect", RUNTIME_NETWORK, gateway_name])
            self._run(["start", gateway_name])
            port_result = self._run(["port", gateway_name, "8080/tcp"])
            port_lines = [line for line in port_result.stdout.splitlines() if line.strip()]
            if not port_lines:
                raise ProvisionerError("Gateway-Port konnte nicht ermittelt werden.")
            match = re.search(r":(\d+)$", port_lines[0])
            if not match:
                raise ProvisionerError("Workspace-Gateway-Port konnte nicht ermittelt werden.")
            host_port = match.group(1)
        except Exception:
            self.remove_owned_resources(container_name, gateway_name)
            raise
        return SandboxHandle(workspace_id, container_name, container_id, policy, f"http://host.docker.internal:{host_port}/?tkn={connection_token}", gateway_name)

    def is_running(self, handle: SandboxHandle) -> bool:
        names = [handle.container_name] + ([handle.gateway_container_name] if handle.gateway_container_name else [])
        for name in names:
            result = self._run(["inspect", "--format", "{{.State.Running}}", name], check=False)
            if result.returncode != 0 or result.stdout.strip().lower() != "true":
                return False
        return True

    def remove_owned_resources(self, container_name: str, gateway_container_name: str | None = None) -> None:
        if not re.fullmatch(r"crafthub-ws-[0-9]+-[a-f0-9]{12}", container_name):
            raise ProvisionerError("Ungültiger CraftHub-Containername.")
        if gateway_container_name and not re.fullmatch(r"crafthub-gw-[0-9]+-[a-f0-9]{12}", gateway_container_name):
            raise ProvisionerError("Ungültiger CraftHub-Gatewayname.")
        self._run(["rm", "--force", container_name], check=False)
        if gateway_container_name:
            self._run(["rm", "--force", gateway_container_name], check=False)
