"""Worker-side orchestration for a safely provisioned workspace.

The service deliberately keeps the control-plane client and the Docker
provisioner separate. A workspace is only reported as RUNNING after the IDE
and its gateway sidecar are both running.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

from backend.app.runtime.provisioner import GVisorProvisioner, SandboxHandle
from backend.app.runtime.worker_agent import RuntimeWorkerAgent


LOGGER = logging.getLogger("crafthub.runtime-worker.service")


class WorkspaceProvisioner(Protocol):
    def provision_openvscode(self, workspace: dict[str, Any]) -> SandboxHandle: ...

    def is_running(self, handle: SandboxHandle) -> bool: ...

    def remove_owned_resources(self, container_name: str, gateway_container_name: str | None = None) -> None: ...


@dataclass(frozen=True)
class ProvisioningOutcome:
    workspace_id: int
    status: str
    error: str | None = None


@dataclass(frozen=True)
class ActiveWorkspace:
    workspace_id: int
    lease_token: str
    handle: SandboxHandle


class RuntimeProvisioningService:
    def __init__(self, agent: RuntimeWorkerAgent, provisioner: WorkspaceProvisioner | None = None):
        self.agent = agent
        self.provisioner = provisioner or GVisorProvisioner()
        self._active: dict[int, ActiveWorkspace] = {}
        self._heartbeat_failures: dict[int, int] = {}

    def run_once(self) -> list[ProvisioningOutcome]:
        outcomes: list[ProvisioningOutcome] = []
        for lease in self.agent.claim_queue():
            outcomes.append(self._provision_lease(lease))
        return outcomes

    def heartbeat_active(self) -> None:
        for workspace_id, active in list(self._active.items()):
            try:
                if not self.provisioner.is_running(active.handle):
                    raise RuntimeError("IDE oder Workspace-Gateway ist nicht mehr aktiv.")
                self.agent.heartbeat(workspace_id, active.lease_token, active.handle.internal_url)
                self._heartbeat_failures.pop(workspace_id, None)
            except Exception as exc:
                failures = self._heartbeat_failures.get(workspace_id, 0) + 1
                self._heartbeat_failures[workspace_id] = failures
                if failures < 3:
                    LOGGER.exception("Heartbeat für Workspace %s ist fehlgeschlagen (%s/3); Wiederholung folgt.", workspace_id, failures)
                    continue
                LOGGER.exception("Heartbeat für Workspace %s ist dreimal fehlgeschlagen; Ressourcen werden entfernt.", workspace_id)
                self._active.pop(workspace_id, None)
                self._heartbeat_failures.pop(workspace_id, None)
                try:
                    self.agent.update_runtime(workspace_id, active.lease_token, "FAILED", failure_reason=str(exc)[:2000])
                except Exception:
                    LOGGER.exception("FAILED-Callback für Workspace %s ist fehlgeschlagen.", workspace_id)
                try:
                    self.provisioner.remove_owned_resources(active.handle.container_name, active.handle.gateway_container_name)
                except Exception:
                    LOGGER.exception("Aufräumen von Workspace %s nach Heartbeat-Fehler ist fehlgeschlagen.", workspace_id)

    def run_forever(self) -> None:
        LOGGER.info("Runtime-Worker-Dauerbetrieb gestartet: poll_interval=%ss", self.agent.config.poll_interval_seconds)
        try:
            while True:
                self.heartbeat_active()
                try:
                    self.run_once()
                except Exception:
                    LOGGER.exception("Queue-Zyklus fehlgeschlagen; nächster Versuch folgt.")
                time.sleep(self.agent.config.poll_interval_seconds)
        except KeyboardInterrupt:
            LOGGER.info("Runtime-Worker wird beendet.")
            self.shutdown()

    def shutdown(self) -> None:
        for workspace_id, active in list(self._active.items()):
            try:
                self.agent.update_runtime(workspace_id, active.lease_token, "STOPPED")
            except Exception:
                LOGGER.exception("STOPPED-Callback für Workspace %s ist fehlgeschlagen.", workspace_id)
            try:
                self.provisioner.remove_owned_resources(active.handle.container_name, active.handle.gateway_container_name)
            except Exception:
                LOGGER.exception("Aufräumen von Workspace %s beim Worker-Shutdown ist fehlgeschlagen.", workspace_id)
            self._active.pop(workspace_id, None)

    def _provision_lease(self, lease: dict[str, Any]) -> ProvisioningOutcome:
        try:
            workspace_id = int(lease["workspace_id"])
            lease_token = str(lease["lease_token"])
            workspace = lease["workspace"]
            if not isinstance(workspace, dict):
                raise RuntimeError("CraftHub lieferte keine gültige Workspace-Beschreibung.")
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("CraftHub lieferte eine ungültige Workspace-Lease.") from exc

        handle: SandboxHandle | None = None
        try:
            handle = self.provisioner.provision_openvscode(workspace)
            if handle.workspace_id != workspace_id or not handle.internal_url:
                raise RuntimeError("Provisioner lieferte keine passende interne IDE-Adresse.")
            self.agent.update_runtime(workspace_id, lease_token, "STARTING")
            if not self.provisioner.is_running(handle):
                raise RuntimeError("IDE oder Workspace-Gateway ist nach dem Start nicht aktiv.")
            self.agent.update_runtime(workspace_id, lease_token, "RUNNING", workspace_url=handle.internal_url)
            self._active[workspace_id] = ActiveWorkspace(workspace_id, lease_token, handle)
            LOGGER.info("Workspace %s ist RUNNING.", workspace_id)
            return ProvisioningOutcome(workspace_id, "RUNNING")
        except Exception as exc:
            message = str(exc)[:2000] or "Unbekannter Provisionierungsfehler"
            LOGGER.exception("Workspace %s konnte nicht sicher gestartet werden.", workspace_id)
            if handle is not None:
                try:
                    self.provisioner.remove_owned_resources(handle.container_name, handle.gateway_container_name)
                except Exception:
                    LOGGER.exception("Aufräumen von Workspace %s ist fehlgeschlagen.", workspace_id)
            try:
                self.agent.update_runtime(workspace_id, lease_token, "FAILED", failure_reason=message)
            except Exception:
                LOGGER.exception("FAILED-Callback für Workspace %s ist fehlgeschlagen.", workspace_id)
            return ProvisioningOutcome(workspace_id, "FAILED", message)
