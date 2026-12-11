from dataclasses import asdict, dataclass

from backend.app.core.config import Settings, get_settings

IMPLEMENTED_RUNTIME_PROVIDERS = {"gvisor"}


@dataclass(frozen=True)
class RuntimeCapability:
    provider: str
    configured: bool
    ready: bool
    isolated: bool
    worker_verified: bool
    isolation_attested: bool
    gateway_ready: bool
    gateway_origin: str | None
    reason: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def get_runtime_capability(settings: Settings | None = None, *, worker_verified: bool = False) -> RuntimeCapability:
    settings = settings or get_settings()
    provider = settings.workspace_runtime_provider.strip().lower() or "disabled"
    origin = settings.workspace_runtime_gateway_origin

    if provider in {"disabled", "none", "off"}:
        return RuntimeCapability(
            provider="disabled",
            configured=False,
            ready=False,
            isolated=False,
            worker_verified=False,
            isolation_attested=False,
            gateway_ready=False,
            gateway_origin=origin,
            reason="Kein Runtime-Provider ist konfiguriert.",
        )

    if provider == "docker" and settings.workspace_runtime_require_isolation:
        return RuntimeCapability(
            provider=provider,
            configured=True,
            ready=False,
            isolated=False,
            worker_verified=worker_verified,
            isolation_attested=False,
            gateway_ready=False,
            gateway_origin=origin,
            reason="Docker allein ist keine ausreichende Sicherheitsgrenze für nicht vertrauenswürdigen Entwicklercode.",
        )

    if provider not in IMPLEMENTED_RUNTIME_PROVIDERS:
        return RuntimeCapability(
            provider=provider,
            configured=True,
            ready=False,
            isolated=False,
            worker_verified=worker_verified,
            isolation_attested=False,
            gateway_ready=False,
            gateway_origin=origin,
            reason=f"Der aktuelle Runtime-Worker unterstützt den Provider {provider!r} noch nicht.",
        )

    isolated = not settings.workspace_runtime_require_isolation or provider in IMPLEMENTED_RUNTIME_PROVIDERS
    isolation_attested = bool(settings.workspace_runtime_isolation_attested)
    gateway_configured = bool(origin)
    gateway_ready = bool(settings.workspace_runtime_gateway_ready)
    ready = worker_verified and gateway_configured and gateway_ready and isolated and (not settings.workspace_runtime_require_isolation or isolation_attested)
    if not worker_verified:
        reason = "Kein authentifizierter Runtime-Worker ist registriert."
    elif not gateway_configured:
        reason = "Die sichere Gateway-Origin ist noch nicht konfiguriert."
    elif not gateway_ready:
        reason = "Das Workspace-Gateway ist noch nicht betriebsbereit."
    elif settings.workspace_runtime_require_isolation and not isolation_attested:
        reason = "Die erforderliche Runtime-Isolation wurde noch nicht attestiert."
    else:
        reason = "Runtime-Worker, Gateway und Isolation sind verifiziert."
    return RuntimeCapability(
        provider=provider,
        configured=True,
        ready=ready,
        isolated=isolated,
        worker_verified=worker_verified,
        isolation_attested=isolation_attested,
        gateway_ready=gateway_ready,
        gateway_origin=origin,
        reason=reason,
    )
