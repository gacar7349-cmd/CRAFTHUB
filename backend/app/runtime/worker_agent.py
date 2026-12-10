"""Small, dependency-light client for the isolated CraftHub runtime worker.

The default control-plane actions do not start developer code. The explicit
``--provision`` action attaches the reviewed gVisor/OpenVSCode provisioner and
reports RUNNING only after the IDE relay has passed its health check.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import signal
import ssl
from dataclasses import dataclass
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


LOGGER = logging.getLogger("crafthub.runtime-worker")


class WorkerConfigError(ValueError):
    pass


class WorkerHTTPError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(f"CraftHub antwortete mit HTTP {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class WorkerConfig:
    control_plane_url: str
    worker_id: str
    provider: str
    worker_secret: str
    ca_bundle: str | None = None
    request_timeout_seconds: float = 10.0
    lease_seconds: int = 900
    max_workspaces: int = 1
    poll_interval_seconds: int = 15

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "WorkerConfig":
        env = os.environ if environ is None else environ
        url = env.get("CRAFTHUB_CONTROL_PLANE_URL", "").strip().rstrip("/")
        worker_id = env.get("CRAFTHUB_WORKER_ID", "").strip()
        provider = env.get("CRAFTHUB_RUNTIME_PROVIDER", "gvisor").strip().lower()
        secret = env.get("CRAFTHUB_RUNTIME_WORKER_SECRET", "").strip()
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise WorkerConfigError("CRAFTHUB_CONTROL_PLANE_URL muss eine HTTPS-URL sein.")
        if not worker_id or len(worker_id) > 120:
            raise WorkerConfigError("CRAFTHUB_WORKER_ID fehlt oder ist zu lang.")
        if not provider or len(provider) > 48:
            raise WorkerConfigError("CRAFTHUB_RUNTIME_PROVIDER fehlt oder ist ungültig.")
        if len(secret) < 32:
            raise WorkerConfigError("CRAFTHUB_RUNTIME_WORKER_SECRET benötigt mindestens 32 Zeichen.")
        try:
            timeout = float(env.get("CRAFTHUB_REQUEST_TIMEOUT_SECONDS", "10"))
            lease_seconds = int(env.get("CRAFTHUB_LEASE_SECONDS", "900"))
            max_workspaces = int(env.get("CRAFTHUB_MAX_WORKSPACES", "1"))
            poll_interval = int(env.get("CRAFTHUB_POLL_INTERVAL_SECONDS", "15"))
        except ValueError as exc:
            raise WorkerConfigError("Worker-Ressourcenparameter sind ungültig.") from exc
        if not 1 <= timeout <= 120:
            raise WorkerConfigError("CRAFTHUB_REQUEST_TIMEOUT_SECONDS muss zwischen 1 und 120 liegen.")
        if not 60 <= lease_seconds <= 3600:
            raise WorkerConfigError("CRAFTHUB_LEASE_SECONDS muss zwischen 60 und 3600 liegen.")
        if not 1 <= max_workspaces <= 20:
            raise WorkerConfigError("CRAFTHUB_MAX_WORKSPACES muss zwischen 1 und 20 liegen.")
        if not 5 <= poll_interval <= 300:
            raise WorkerConfigError("CRAFTHUB_POLL_INTERVAL_SECONDS muss zwischen 5 und 300 liegen.")
        return cls(
            control_plane_url=url,
            worker_id=worker_id,
            provider=provider,
            worker_secret=secret,
            ca_bundle=env.get("CRAFTHUB_CA_BUNDLE") or None,
            request_timeout_seconds=timeout,
            lease_seconds=lease_seconds,
            max_workspaces=max_workspaces,
            poll_interval_seconds=poll_interval,
        )


def handshake_signature(worker_id: str, provider: str, nonce: str, timestamp: int, secret: str) -> str:
    message = f"{worker_id}|{provider}|{nonce}|{timestamp}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _request_worker_shutdown(_: int, __: Any) -> None:
    raise KeyboardInterrupt


class RuntimeWorkerAgent:
    def __init__(self, config: WorkerConfig, opener: Callable[..., Any] = urlopen):
        self.config = config
        self._opener = opener
        self._session_token: str | None = None

    def _ssl_context(self) -> ssl.SSLContext:
        if self.config.ca_bundle:
            return ssl.create_default_context(cafile=self.config.ca_bundle)
        return ssl.create_default_context()

    def _post(self, path: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> dict[str, Any]:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request = Request(
            f"{self.config.control_plane_url}{path}",
            data=body,
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        try:
            with self._opener(request, timeout=self.config.request_timeout_seconds, context=self._ssl_context()) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("detail", "Unbekannter Fehler")
            except (json.JSONDecodeError, UnicodeDecodeError):
                detail = "Unbekannter HTTP-Fehler"
            raise WorkerHTTPError(exc.code, str(detail)) from exc
        except URLError as exc:
            raise RuntimeError(f"CraftHub-Control-Plane ist nicht erreichbar: {exc.reason}") from exc
        if not isinstance(result, dict):
            raise RuntimeError("CraftHub lieferte kein gültiges JSON-Objekt.")
        return result

    def authenticate(self) -> dict[str, Any]:
        challenge = self._post(
            "/api/v1/workspaces/runtime/handshake/challenge",
            {"worker_id": self.config.worker_id, "provider": self.config.provider},
        )
        signature = handshake_signature(
            self.config.worker_id,
            self.config.provider,
            challenge["nonce"],
            int(challenge["timestamp"]),
            self.config.worker_secret,
        )
        verified = self._post(
            "/api/v1/workspaces/runtime/handshake/verify",
            {
                "worker_id": self.config.worker_id,
                "provider": self.config.provider,
                "nonce": challenge["nonce"],
                "timestamp": challenge["timestamp"],
                "signature": signature,
            },
        )
        self._session_token = verified["session_token"]
        LOGGER.info("Runtime-Worker authentifiziert: worker_id=%s provider=%s", self.config.worker_id, self.config.provider)
        return verified

    def _authenticated_post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._session_token:
            self.authenticate()
        headers = {
            "X-CraftHub-Runtime-Worker": self.config.worker_id,
            "X-CraftHub-Runtime-Session": self._session_token or "",
        }
        try:
            return self._post(path, payload, headers=headers)
        except WorkerHTTPError as exc:
            if exc.status_code != 401:
                raise
            self._session_token = None
            self.authenticate()
            return self._post(
                path,
                payload,
                headers={
                    "X-CraftHub-Runtime-Worker": self.config.worker_id,
                    "X-CraftHub-Runtime-Session": self._session_token or "",
                },
            )

    def claim_queue(self) -> list[dict[str, Any]]:
        result = self._authenticated_post(
            "/api/v1/workspaces/runtime/queue/claim",
            {"max_items": self.config.max_workspaces, "lease_seconds": self.config.lease_seconds},
        )
        leases = result.get("leases", [])
        if not isinstance(leases, list):
            raise RuntimeError("CraftHub lieferte keine gültige Lease-Liste.")
        LOGGER.info("Runtime-Queue geprüft: leases=%s", len(leases))
        return leases

    def update_runtime(
        self,
        workspace_id: int,
        lease_token: str,
        status: str,
        *,
        workspace_url: str | None = None,
        failure_reason: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(workspace_id, int) or workspace_id < 1:
            raise ValueError("Workspace-ID ist ungültig.")
        if not lease_token:
            raise ValueError("Workspace-Lease fehlt.")
        payload: dict[str, Any] = {
            "provider": self.config.provider,
            "status": status,
            "lease_token": lease_token,
        }
        if workspace_url is not None:
            payload["workspace_url"] = workspace_url
        if failure_reason is not None:
            payload["failure_reason"] = failure_reason[:2000]
        return self._authenticated_post(f"/api/v1/workspaces/{workspace_id}/runtime", payload)

    def heartbeat(self, workspace_id: int, lease_token: str, workspace_url: str | None = None) -> dict[str, Any]:
        if not isinstance(workspace_id, int) or workspace_id < 1:
            raise ValueError("Workspace-ID ist ungültig.")
        if not lease_token:
            raise ValueError("Workspace-Lease fehlt.")
        payload: dict[str, Any] = {"provider": self.config.provider, "lease_token": lease_token}
        if workspace_url is not None:
            payload["workspace_url"] = workspace_url
        return self._authenticated_post(f"/api/v1/workspaces/{workspace_id}/runtime/heartbeat", payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CraftHub isolierter Runtime-Worker")
    parser.add_argument("--handshake", action="store_true", help="Worker authentifizieren, aber keinen Workspace claimen")
    parser.add_argument("--claim", action="store_true", help="Queue einmal prüfen und Workspaces leasen")
    parser.add_argument("--provision", action="store_true", help="Workspaces einmalig leasen, isolierte IDE plus Relay starten und Status melden")
    parser.add_argument("--serve", action="store_true", help="Worker dauerhaft mit Queue-Polling und Lease-Heartbeats ausführen")
    args = parser.parse_args(argv)
    if sum((args.handshake, args.claim, args.provision, args.serve)) != 1:
        parser.error("Genau eine Aktion auswählen: --handshake, --claim, --provision oder --serve")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = WorkerConfig.from_env()
    agent = RuntimeWorkerAgent(config)
    if args.handshake:
        agent.authenticate()
        return 0
    if args.provision or args.serve:
        from backend.app.runtime.worker_service import RuntimeProvisioningService

        service = RuntimeProvisioningService(agent)
        if args.serve:
            signal.signal(signal.SIGTERM, _request_worker_shutdown)
            service.run_forever()
            return 0
        outcomes = service.run_once()
        for outcome in outcomes:
            LOGGER.info("Workspace-Provisionierung: workspace_id=%s status=%s", outcome.workspace_id, outcome.status)
        return 0 if all(outcome.status == "RUNNING" for outcome in outcomes) else 1
    leases = agent.claim_queue()
    for lease in leases:
        LOGGER.info("Workspace geleast: workspace_id=%s lease_id=%s", lease.get("workspace_id"), lease.get("lease_id"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
