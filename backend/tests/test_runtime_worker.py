import hashlib
import hmac

import pytest

from backend.app.runtime.provisioner import SandboxHandle, SandboxPolicy
from backend.app.runtime.worker_agent import RuntimeWorkerAgent, WorkerConfig, WorkerConfigError, handshake_signature
from backend.app.runtime.worker_service import RuntimeProvisioningService


def test_worker_signature_matches_control_plane_contract() -> None:
    secret = "worker-secret-012345678901234567890123"
    actual = handshake_signature("worker-1", "gvisor", "nonce-value", 123456, secret)
    expected = hmac.new(secret.encode(), b"worker-1|gvisor|nonce-value|123456", hashlib.sha256).hexdigest()
    assert actual == expected


def test_worker_config_requires_https_and_long_secret() -> None:
    with pytest.raises(WorkerConfigError, match="HTTPS"):
        WorkerConfig.from_env({
            "CRAFTHUB_CONTROL_PLANE_URL": "http://localhost",
            "CRAFTHUB_WORKER_ID": "worker-1",
            "CRAFTHUB_RUNTIME_PROVIDER": "gvisor",
            "CRAFTHUB_RUNTIME_WORKER_SECRET": "short",
        })

    with pytest.raises(WorkerConfigError, match="mindestens 32"):
        WorkerConfig.from_env({
            "CRAFTHUB_CONTROL_PLANE_URL": "https://localhost",
            "CRAFTHUB_WORKER_ID": "worker-1",
            "CRAFTHUB_RUNTIME_PROVIDER": "gvisor",
            "CRAFTHUB_RUNTIME_WORKER_SECRET": "short",
        })


def test_worker_config_rejects_invalid_limits() -> None:
    with pytest.raises(WorkerConfigError, match="zwischen 60 und 3600"):
        WorkerConfig.from_env({
            "CRAFTHUB_CONTROL_PLANE_URL": "https://localhost",
            "CRAFTHUB_WORKER_ID": "worker-1",
            "CRAFTHUB_RUNTIME_PROVIDER": "gvisor",
            "CRAFTHUB_RUNTIME_WORKER_SECRET": "worker-secret-012345678901234567890123",
            "CRAFTHUB_LEASE_SECONDS": "10",
        })

    with pytest.raises(WorkerConfigError, match="POLL_INTERVAL"):
        WorkerConfig.from_env({
            "CRAFTHUB_CONTROL_PLANE_URL": "https://localhost",
            "CRAFTHUB_WORKER_ID": "worker-1",
            "CRAFTHUB_RUNTIME_PROVIDER": "gvisor",
            "CRAFTHUB_RUNTIME_WORKER_SECRET": "worker-secret-012345678901234567890123",
            "CRAFTHUB_POLL_INTERVAL_SECONDS": "2",
        })


class FakeAgent:
    def __init__(self) -> None:
        self.updates: list[tuple[int, str, str, str | None]] = []
        self.heartbeats: list[int] = []
        self.config = type("Config", (), {"poll_interval_seconds": 5})()

    def claim_queue(self) -> list[dict]:
        return [{"workspace_id": 7, "lease_token": "lease-token", "workspace": {"id": 7, "resource_policy": {}}}]

    def update_runtime(self, workspace_id: int, lease_token: str, status: str, *, workspace_url: str | None = None, failure_reason: str | None = None) -> dict:
        self.updates.append((workspace_id, lease_token, status, workspace_url or failure_reason))
        return {"status": status}

    def heartbeat(self, workspace_id: int, lease_token: str, workspace_url: str | None = None) -> dict:
        self.heartbeats.append(workspace_id)
        return {"status": "ok"}


class FlakyAgent(FakeAgent):
    def __init__(self) -> None:
        super().__init__()
        self.fail_heartbeats = 2

    def heartbeat(self, workspace_id: int, lease_token: str, workspace_url: str | None = None) -> dict:
        self.heartbeats.append(workspace_id)
        if self.fail_heartbeats:
            self.fail_heartbeats -= 1
            raise RuntimeError("temporärer Control-Plane-Fehler")
        return {"status": "ok"}


class FakeProvisioner:
    def __init__(self, running: bool = True) -> None:
        self.running = running
        self.removed: list[tuple[str, str | None]] = []
        self.handle = SandboxHandle(7, "crafthub-ws-7-aaaaaaaaaaaa", "container", SandboxPolicy(), "http://host.docker.internal:39991/?tkn=token", "crafthub-gw-7-bbbbbbbbbbbb")

    def provision_openvscode(self, workspace: dict) -> SandboxHandle:
        return self.handle

    def is_running(self, handle: SandboxHandle) -> bool:
        return self.running

    def remove_owned_resources(self, container_name: str, gateway_container_name: str | None = None) -> None:
        self.removed.append((container_name, gateway_container_name))


def test_worker_service_reports_running_only_after_both_containers_are_running() -> None:
    agent = FakeAgent()
    service = RuntimeProvisioningService(agent, FakeProvisioner())
    result = service.run_once()
    assert result[0].status == "RUNNING"
    assert [item[2] for item in agent.updates] == ["STARTING", "RUNNING"]
    assert agent.updates[-1][3].startswith("http://host.docker.internal")


def test_worker_service_cleans_up_and_reports_failure() -> None:
    agent = FakeAgent()
    provisioner = FakeProvisioner(running=False)
    result = RuntimeProvisioningService(agent, provisioner).run_once()
    assert result[0].status == "FAILED"
    assert provisioner.removed == [("crafthub-ws-7-aaaaaaaaaaaa", "crafthub-gw-7-bbbbbbbbbbbb")]
    assert agent.updates[-1][2] == "FAILED"


def test_worker_service_renews_active_lease_and_shuts_down_cleanly() -> None:
    agent = FakeAgent()
    provisioner = FakeProvisioner()
    service = RuntimeProvisioningService(agent, provisioner)
    assert service.run_once()[0].status == "RUNNING"
    service.heartbeat_active()
    assert agent.heartbeats == [7]
    service.shutdown()
    assert agent.updates[-1][2] == "STOPPED"
    assert provisioner.removed == [("crafthub-ws-7-aaaaaaaaaaaa", "crafthub-gw-7-bbbbbbbbbbbb")]


def test_worker_service_keeps_runtime_for_transient_heartbeat_failures() -> None:
    agent = FlakyAgent()
    provisioner = FakeProvisioner()
    service = RuntimeProvisioningService(agent, provisioner)
    assert service.run_once()[0].status == "RUNNING"
    service.heartbeat_active()
    service.heartbeat_active()
    assert 7 in service._active
    assert provisioner.removed == []
