import { FormEvent, StrictMode, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";
import "./messenger.css";
import "./messenger-overrides.css";
import "./messenger-flow.css";
import "./overhaul.css";

type User = { id: number; username: string; email: string; role: string; is_active?: boolean; age_group?: string; parental_consent_verified?: boolean };
type PublicUser = { id: number; username: string; parent_supervised?: boolean };
type Summary = { user: User; permissions: { admin_panel: boolean }; counts: { users: number; audit_events: number } };
type AdminUser = User & { email_verified: boolean; created_at: string; parent_account?: { id: number | null; email: string; status: "ACTIVE" | "INVITED"; is_active: boolean; password_set: boolean; created_at: string; last_login_at: string | null } | null };
type Registration = { id: number; username: string; email: string; status: string; email_verified: boolean; birth_date: string | null; age_group: string; parent_email: string | null; parental_consent_required: boolean; parental_consent_verified: boolean; expires_at: string; created_at: string };

function formatApiError(detail: unknown, fallback = "Die Anfrage ist fehlgeschlagen."): string {
  if (typeof detail === "string" && detail.trim()) return detail;

  if (Array.isArray(detail)) {
    const messages = detail
      .map(item => {
        if (typeof item === "string") return item;
        if (!item || typeof item !== "object") return "";
        const error = item as Record<string, unknown>;
        return typeof error.msg === "string" ? error.msg : typeof error.message === "string" ? error.message : "";
      })
      .filter(Boolean);
    if (messages.length > 0) return [...new Set(messages)].join(" ");
  }

  if (detail && typeof detail === "object") {
    const error = detail as Record<string, unknown>;
    for (const key of ["message", "msg", "detail", "error"]) {
      const message = formatApiError(error[key], "");
      if (message) return message;
    }
  }

  return fallback;
}

async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch((import.meta.env.VITE_API_URL || "") + path, { ...options, credentials: "include", headers: { "Content-Type": "application/json", ...(options.headers || {}) } });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(formatApiError(data?.detail ?? data));
  return data;
}

type NotificationItem = { id: number; kind: string; title: string; body: string; target_type: string | null; target_id: string | null; read_at: string | null; created_at: string };

function NotificationCenter() {
  const [open, setOpen] = useState(false);
  const [count, setCount] = useState(0);
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [error, setError] = useState("");

  async function refreshCount() {
    try { setCount((await api<{ count: number }>("/api/v1/notifications/unread-count")).count); }
    catch (e) { setError(e instanceof Error ? e.message : "Benachrichtigungen konnten nicht geladen werden."); }
  }

  async function load() {
    try { setItems(await api<NotificationItem[]>("/api/v1/notifications?limit=30")); await refreshCount(); }
    catch (e) { setError(e instanceof Error ? e.message : "Benachrichtigungen konnten nicht geladen werden."); }
  }

  useEffect(() => { void refreshCount(); const timer = window.setInterval(() => void refreshCount(), 10000); return () => window.clearInterval(timer); }, []);
  useEffect(() => { if (open) void load(); }, [open]);

  async function markRead(id: number) {
    try { await api("/api/v1/notifications/" + id + "/read", { method: "POST" }); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Benachrichtigung konnte nicht aktualisiert werden."); }
  }

  async function markAllRead() {
    try { await api("/api/v1/notifications/read-all", { method: "POST" }); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Benachrichtigungen konnten nicht aktualisiert werden."); }
  }

  return <div className="notification-center"><button className="notification-button" type="button" onClick={() => setOpen(value => !value)} aria-label="Benachrichtigungen">♢<span>Benachrichtigungen</span>{count > 0 && <b>{count > 99 ? "99+" : count}</b>}</button>{open && <div className="notification-popover"><div className="notification-head"><strong>Benachrichtigungen</strong><button className="small" type="button" onClick={() => void markAllRead()}>Alle gelesen</button></div>{error && <p className="error">{error}</p>}{items.length === 0 && <p className="muted">Keine Benachrichtigungen.</p>}{items.map(item => <button className={item.read_at ? "notification-item read" : "notification-item"} type="button" key={item.id} onClick={() => void markRead(item.id)}><strong>{item.title}</strong><span>{item.body}</span><small>{new Date(item.created_at).toLocaleString()}</small></button>)}</div>}</div>;
}

type SecurityOverview = { users: { total: number; active: number; inactive: number; unverified: number }; roles: Record<string, number>; pending_registrations: number; pending_skill_requests: number; pending_task_approvals: number; unread_notifications: number; audit_events: number };
type SecurityCheck = { key: string; label: string; ok: boolean; severity: string };
type SecurityAudit = { id: number; actor_id: number | null; action: string; target_type: string; target_id: string | null; details: string | null; created_at: string };

function SecurityCenter() {
  const [overview, setOverview] = useState<SecurityOverview | null>(null);
  const [checks, setChecks] = useState<SecurityCheck[]>([]);
  const [audit, setAudit] = useState<SecurityAudit[]>([]);
  const [error, setError] = useState("");
  async function load() {
    try { const [summary, checkData, auditData] = await Promise.all([api<SecurityOverview>("/api/v1/security/overview"), api<{ checks: SecurityCheck[] }>("/api/v1/security/checks"), api<SecurityAudit[]>("/api/v1/security/audit?limit=12")]); setOverview(summary); setChecks(checkData.checks); setAudit(auditData); }
    catch (e) { setError(e instanceof Error ? e.message : "Security Center konnte nicht geladen werden."); }
  }
  useEffect(() => { void load(); }, []);
  return <section className="security-center"><div className="section-head"><div><p className="eyebrow">SECURITY COMMAND CENTER</p><h2>Sicherheitsstatus</h2></div><span className="pill">Owner/Admin</span></div>{error && <p className="error">{error}</p>}<div className="security-stats">{[["Aktive Nutzer", overview?.users.active], ["Gesperrt", overview?.users.inactive], ["Offene Registrierungen", overview?.pending_registrations], ["Prüfungen offen", (overview?.pending_skill_requests || 0) + (overview?.pending_task_approvals || 0)]].map(([label, value]) => <div className="stat" key={String(label)}><span>{label}</span><strong>{value ?? "—"}</strong></div>)}</div><div className="security-checks">{checks.map(check => <div className={check.ok ? "security-check ok" : "security-check failed"} key={check.key}><span>{check.ok ? "✓" : "!"}</span><div><strong>{check.label}</strong><small>{check.ok ? "OK" : check.severity + " · Prüfung erforderlich"}</small></div></div>)}</div><div className="audit-list"><h3>Letzte Sicherheitsereignisse</h3>{audit.length === 0 && <p className="muted">Noch keine Ereignisse.</p>}{audit.map(item => <article className="audit-row" key={item.id}><div><strong>{item.action}</strong><small>{item.target_type}{item.target_id ? " · " + item.target_id : ""}</small></div><time>{new Date(item.created_at).toLocaleString()}</time></article>)}</div></section>;
}

function Auth({ onLogin, onParentLogin }: { onLogin: (user: User) => void; onParentLogin: () => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [verificationUrl, setVerificationUrl] = useState<string | null>(null);
  const [parentConsentUrl, setParentConsentUrl] = useState<string | null>(null);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(""); setMessage(""); setVerificationUrl(null); setParentConsentUrl(null);
    const values = Object.fromEntries(new FormData(event.currentTarget).entries());
    try {
      if (mode === "login") {
        const result = await api<{ user: User }>("/api/v1/auth/login", { method: "POST", body: JSON.stringify(values) });
        onLogin(result.user);
      } else {
        const parentEmail = typeof values.parent_email === "string" ? values.parent_email.trim() : "";
        const result = await api<{ message: string; verification_url?: string; parental_consent_url?: string }>("/api/v1/auth/register", { method: "POST", body: JSON.stringify({ ...values, parent_email: parentEmail || null, accept_terms: values.accept_terms === "on", accept_privacy: values.accept_privacy === "on", accept_youth_safety: values.accept_youth_safety === "on" }) });
        setMessage(result.message); setVerificationUrl(result.verification_url || null); setParentConsentUrl(result.parental_consent_url || null);
      }
    } catch (e) { setError(e instanceof Error ? e.message : "Unbekannter Fehler"); }
  }
  return <main className="auth-page"><div className="auth-card"><div className="brand">CRAFT<span>HUB</span></div><p className="eyebrow">PRIVATE DEVELOPER NETWORK</p><h1>{mode === "login" ? "Willkommen zurück." : "Teamzugang anfragen."}</h1><p className="muted">{mode === "login" ? "Melde dich sicher an." : "Deine Anfrage wird innerhalb von 24 Stunden geprüft."}</p><form onSubmit={submit}>{mode === "register" && <><label>Benutzername<input name="username" placeholder="z. B. Steve" minLength={3} required /></label><label>Geburtsdatum<input name="birth_date" type="date" max={new Date(new Date().setFullYear(new Date().getFullYear() - 6)).toISOString().slice(0, 10)} required /></label><label>Eltern-E-Mail <small className="muted">für Nutzer unter 16 Jahren erforderlich</small><input name="parent_email" type="email" placeholder="eltern@example.com" /></label></>}<label>E-Mail<input name="email" type="email" placeholder="name@beispiel.de" required /></label><label>Passwort<input name="password" type="password" placeholder="Mindestens 12 Zeichen" minLength={12} required /></label>{mode === "register" && <><label>Passwort wiederholen<input name="password_confirmation" type="password" placeholder="Passwort erneut eingeben" minLength={12} required /></label><label className="check"><input name="accept_terms" type="checkbox" required /> Nutzungsbedingungen akzeptieren</label><label className="check"><input name="accept_privacy" type="checkbox" required /> Datenschutzerklärung akzeptieren</label><label className="check"><input name="accept_youth_safety" type="checkbox" required /> Jugendschutz- und Kontaktregeln akzeptieren</label></>}<button type="submit">{mode === "login" ? "Anmelden" : "Registrierung senden"}</button></form>{error && <p className="error" role="alert">{error}</p>}{message && <p className="success" role="status">{message}</p>}{verificationUrl && <p className="demo-link"><a href={verificationUrl}>E-Mail-Verifizierung für lokale Demo öffnen</a></p>}{parentConsentUrl && <p className="demo-link"><a href={parentConsentUrl}>Elternfreigabe für lokale Demo öffnen</a></p>}<button type="button" className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>{mode === "login" ? "Noch keinen Zugang? Registrieren" : "Bereits registriert? Anmelden"}</button><button type="button" className="link" onClick={onParentLogin}>Elternkonto anmelden</button></div></main>;
}

function AdminPanel() {
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [registrations, setRegistrations] = useState<Registration[]>([]);
  const [overview, setOverview] = useState<Record<string, number>>({});
  const [error, setError] = useState("");
  const [adminTab, setAdminTab] = useState<"overview" | "requests" | "users" | "security">("overview");
  const [userFilter, setUserFilter] = useState("");
  async function load() { try { const [list, stats, requests] = await Promise.all([api<AdminUser[]>("/api/v1/admin/users"), api<Record<string, number>>("/api/v1/admin/overview"), api<Registration[]>("/api/v1/admin/registrations")]); setUsers(list); setOverview(stats); setRegistrations(requests); } catch (e) { setError(e instanceof Error ? e.message : "Admin-Daten konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function updateRole(id: number, role: string) { try { await api("/api/v1/admin/users/" + id + "/role", { method: "PATCH", body: JSON.stringify({ role }) }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Rolle konnte nicht geändert werden."); } }
  async function updateStatus(user: AdminUser) { try { await api("/api/v1/admin/users/" + user.id + "/status", { method: "PATCH", body: JSON.stringify({ is_active: !user.is_active }) }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Status konnte nicht geändert werden."); } }
  async function deleteUser(user: AdminUser) { if (!window.confirm("Diesen Benutzer endgültig aus der Datenbank löschen? Der Account und seine zugehörigen Daten werden dauerhaft entfernt.")) return; try { await api("/api/v1/admin/users/" + user.id, { method: "DELETE" }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Benutzer konnte nicht endgültig gelöscht werden."); } }
  async function decide(id: number, action: "approve" | "reject") { try { const suffix = action === "reject" ? "?reason=" + encodeURIComponent("Durch Admin abgelehnt") : ""; const result = await api<{ parent_access_url?: string }>("/api/v1/admin/registrations/" + id + "/" + action + suffix, { method: "POST" }); if (result.parent_access_url) window.prompt("Elternaufsicht-Link kopieren und sicher an den Elternteil übergeben:", window.location.origin + result.parent_access_url); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Registrierungsanfrage konnte nicht bearbeitet werden."); } }
  const pendingRegistrations = registrations.filter(item => item.status === "PENDING");
  const filteredUsers = users.filter(user => (user.username + " " + user.email + " " + user.role).toLowerCase().includes(userFilter.toLowerCase()));
  return <section className="admin admin-command-center"><div className="admin-hero"><div><p className="eyebrow">ADMIN COMMAND CENTER</p><h2>Teamverwaltung</h2><p className="muted">Konten, Zugänge und Sicherheitsereignisse an einem kontrollierten Ort.</p></div><div className="admin-hero-actions"><span className="pill">Geschützt</span><button className="small" type="button" onClick={() => void load()}>↻ Aktualisieren</button></div></div>{error && <p className="error" role="alert">{error}</p>}<div className="admin-stats">{[["Nutzer", overview.users], ["Aktiv", overview.active_users], ["Offene Anfragen", overview.pending_registrations], ["Audit-Ereignisse", overview.audit_events]].map(([label, value], index) => <div className="admin-stat" key={String(label)}><span className="admin-stat-icon" aria-hidden="true">{["◉", "✓", "!", "⌁"][index]}</span><span><small>{label}</small><strong>{value ?? "—"}</strong></span></div>)}</div><nav className="admin-tabs" aria-label="Administrationsbereiche"><button type="button" className={adminTab === "overview" ? "admin-tab active" : "admin-tab"} onClick={() => setAdminTab("overview")}>Übersicht</button><button type="button" className={adminTab === "requests" ? "admin-tab active" : "admin-tab"} onClick={() => setAdminTab("requests")}>Anfragen <span>{pendingRegistrations.length}</span></button><button type="button" className={adminTab === "users" ? "admin-tab active" : "admin-tab"} onClick={() => setAdminTab("users")}>Benutzer <span>{users.length}</span></button><button type="button" className={adminTab === "security" ? "admin-tab active" : "admin-tab"} onClick={() => setAdminTab("security")}>Sicherheit</button></nav>{adminTab === "overview" && <div className="admin-overview-grid"><article className="admin-panel-card admin-welcome-card"><p className="eyebrow">ÜBERSICHT</p><h3>Was steht heute an?</h3><p className="muted">Arbeite gezielt mit den Bereichen, die gerade Aufmerksamkeit benötigen.</p><div className="admin-quick-actions"><button type="button" onClick={() => setAdminTab("requests")}><span>!</span><strong>{pendingRegistrations.length} offene Anfrage{pendingRegistrations.length === 1 ? "" : "n"}</strong><small>Registrierungen prüfen</small><b>→</b></button><button type="button" onClick={() => setAdminTab("users")}><span>◉</span><strong>{users.length} Benutzerkonten</strong><small>Rollen und Zugänge verwalten</small><b>→</b></button><button type="button" onClick={() => setAdminTab("security")}><span>◇</span><strong>Security Center</strong><small>Checks und Audit öffnen</small><b>→</b></button></div></article><article className="admin-panel-card admin-snapshot-card"><p className="eyebrow">KONTROLLSTATUS</p><h3>Systemzugang</h3><div className="admin-status-list"><div><span className="status active">Aktiv</span><strong>{overview.active_users ?? "—"} aktive Konten</strong><small>Benutzer können sich anmelden.</small></div><div><span className={pendingRegistrations.length > 0 ? "status warning" : "status active"}>{pendingRegistrations.length > 0 ? "Prüfen" : "Sauber"}</span><strong>{pendingRegistrations.length} offene Registrierung{pendingRegistrations.length === 1 ? "" : "en"}</strong><small>Freigaben bleiben serverseitig geschützt.</small></div><div><span className="status active">Audit</span><strong>{overview.audit_events ?? "—"} Ereignisse protokolliert</strong><small>Privilegierte Aktionen bleiben nachvollziehbar.</small></div></div></article></div>}{adminTab === "requests" && <section className="admin-panel-card admin-table-panel"><div className="admin-panel-heading"><div><p className="eyebrow">ZUGANGSKONTROLLE</p><h3>Neue Registrierungsanfragen</h3><p className="muted">E-Mail, Altersgruppe und gegebenenfalls Elternfreigabe müssen bestätigt sein.</p></div><span className="status active">{pendingRegistrations.length} offen</span></div><div className="table-wrap"><table><thead><tr><th>Nutzer</th><th>E-Mail</th><th>Altersgruppe</th><th>Elternfreigabe</th><th>Bestätigt</th><th>Gültig bis</th><th>Aktion</th></tr></thead><tbody>{pendingRegistrations.map(item => <tr key={item.id}><td><strong>{item.username}</strong></td><td><strong>{item.email}</strong>{item.parent_email && <small className="muted">Eltern: {item.parent_email}</small>}</td><td>{item.age_group}</td><td>{item.parental_consent_required ? <span className={item.parental_consent_verified ? "status active" : "status warning"}>{item.parental_consent_verified ? "Ja" : "Offen"}</span> : <span className="status active">Nicht erforderlich</span>}</td><td><span className={item.email_verified ? "status active" : "status"}>{item.email_verified ? "Ja" : "Nein"}</span></td><td>{new Date(item.expires_at).toLocaleString()}</td><td><button className="small approve" disabled={!item.email_verified || (item.parental_consent_required && !item.parental_consent_verified)} onClick={() => void decide(item.id, "approve")}>Freigeben</button> <button className="small" onClick={() => void decide(item.id, "reject")}>Ablehnen</button></td></tr>)}{pendingRegistrations.length === 0 && <tr><td colSpan={7}><div className="admin-empty-state"><span>✓</span><strong>Keine offenen Anfragen</strong><small>Alle Registrierungen wurden bearbeitet.</small></div></td></tr>}</tbody></table></div></section>}{adminTab === "users" && <section className="admin-panel-card admin-table-panel"><div className="admin-panel-heading"><div><p className="eyebrow">MITGLIEDER</p><h3>Benutzerkonten</h3><p className="muted">Rollen und Zugänge werden sofort serverseitig geprüft.</p></div><span className="status active">{filteredUsers.length} Treffer</span></div><div className="admin-list-toolbar"><input value={userFilter} onChange={event => setUserFilter(event.target.value)} placeholder="Benutzer, E-Mail oder Rolle suchen …" aria-label="Benutzer suchen" /><span className="muted">Filtere die Liste direkt während der Eingabe.</span></div><div className="table-wrap"><table><thead><tr><th>Nutzer</th><th>E-Mail</th><th>Rolle</th><th>Status</th><th>Aktion</th></tr></thead><tbody>{filteredUsers.map(user => <tr key={user.id}><td><div className="admin-user-cell"><span className="admin-user-avatar">{user.username.slice(0, 1).toUpperCase()}</span><strong>{user.username}</strong></div>{user.parent_account && <details className="parent-account-details"><summary>Elternkonto anzeigen</summary><div><strong>{user.parent_account.email}</strong><small>{user.parent_account.status === "ACTIVE" ? "Aktiv eingerichtet" : "Einrichtung ausstehend"}</small><small>{user.parent_account.last_login_at ? "Letzter Login: " + new Date(user.parent_account.last_login_at).toLocaleString() : "Noch kein Eltern-Login"}</small></div></details>}</td><td>{user.email}</td><td><select value={user.role} onChange={event => void updateRole(user.id, event.target.value)} aria-label={user.username + " Rolle"}><option>OWNER</option><option>ADMIN</option><option>DEVELOPER</option><option>MEMBER</option><option>GUEST</option></select></td><td><span className={user.is_active ? "status active" : "status"}>{user.is_active ? "Aktiv" : "Gesperrt"}</span></td><td><button className="small" onClick={() => void updateStatus(user)}>{user.is_active ? "Sperren" : "Aktivieren"}</button> <button className="small danger" onClick={() => void deleteUser(user)}>Löschen</button></td></tr>)}{filteredUsers.length === 0 && <tr><td colSpan={5}><div className="admin-empty-state"><span>⌕</span><strong>Keine Benutzer gefunden</strong><small>Ändere den Filter und versuche es erneut.</small></div></td></tr>}</tbody></table></div></section>}{adminTab === "security" && <div className="admin-security-panel"><SecurityCenter /></div>}</section>;
}

type AuthSession = { id: number; current: boolean; ip_address: string; user_agent?: string | null; created_at: string; last_seen_at: string; expires_at: string };
type ManagedSession = Omit<AuthSession, "current"> & { user_id: number; username: string };

function PasswordManager() {
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(""); setMessage("");
    const values = Object.fromEntries(new FormData(event.currentTarget).entries());
    try { const result = await api<{ revoked_sessions: number }>("/api/v1/auth/password", { method: "POST", body: JSON.stringify(values) }); event.currentTarget.reset(); setMessage("Passwort geändert. " + result.revoked_sessions + " weitere Sitzung(en) wurden beendet."); }
    catch (e) { setError(e instanceof Error ? e.message : "Passwort konnte nicht geändert werden."); }
  }
  return <div className="password-manager"><h3>Passwort ändern</h3><form onSubmit={submit}><input name="current_password" type="password" placeholder="Aktuelles Passwort" required /><input name="new_password" type="password" placeholder="Neues Passwort (mind. 12 Zeichen)" minLength={12} required /><input name="password_confirmation" type="password" placeholder="Neues Passwort wiederholen" minLength={12} required /><button className="small approve" type="submit">Passwort speichern</button></form>{error && <p className="error">{error}</p>}{message && <p className="success">{message}</p>}</div>;
}

function SessionManager() {
  const [sessions, setSessions] = useState<AuthSession[]>([]);
  const [adminUsers, setAdminUsers] = useState<AdminUser[]>([]);
  const [managedUserId, setManagedUserId] = useState<number | null>(null);
  const [managedSessions, setManagedSessions] = useState<ManagedSession[]>([]);
  const [error, setError] = useState("");
  async function load() {
    try { setSessions(await api<AuthSession[]>("/api/v1/auth/sessions")); }
    catch (e) { setError(e instanceof Error ? e.message : "Sitzungen konnten nicht geladen werden."); }
  }
  useEffect(() => { void load(); void api<AdminUser[]>("/api/v1/admin/users").then(setAdminUsers).catch(() => undefined); }, []);
  async function revoke(id: number) {
    try { await api("/api/v1/auth/sessions/" + id, { method: "DELETE" }); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Sitzung konnte nicht beendet werden."); }
  }
  async function revokeOthers() {
    if (!window.confirm("Alle anderen aktiven Sitzungen beenden?")) return;
    try { await api("/api/v1/auth/sessions/revoke-others", { method: "POST" }); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Andere Sitzungen konnten nicht beendet werden."); }
  }
  async function inspectUser(userId: number) {
    setManagedUserId(userId);
    try { setManagedSessions(await api<ManagedSession[]>("/api/v1/admin/users/" + userId + "/sessions")); }
    catch (e) { setManagedSessions([]); setError(e instanceof Error ? e.message : "Nutzer-Sitzungen konnten nicht geladen werden."); }
  }
  async function revokeManaged(userId: number, sessionId: number) {
    try { await api("/api/v1/admin/users/" + userId + "/sessions/" + sessionId, { method: "DELETE" }); await inspectUser(userId); }
    catch (e) { setError(e instanceof Error ? e.message : "Nutzer-Sitzung konnte nicht beendet werden."); }
  }
  return <section className="session-manager"><div className="section-head"><div><p className="eyebrow">KONTO-SICHERHEIT</p><h2>Aktive Sitzungen</h2></div><div><button className="small" type="button" onClick={() => void load()}>Aktualisieren</button> <button className="small danger" type="button" onClick={() => void revokeOthers()}>Andere beenden</button></div></div><p className="muted">Beende einzelne Zugänge serverseitig. Ein widerrufener Zugang bleibt auch mit vorhandenem Cookie gesperrt.</p>{error && <p className="error">{error}</p>}<div className="session-list">{sessions.length === 0 && <p className="muted">Keine aktiven Sitzungen gefunden.</p>}{sessions.map(session => <article className="session-row" key={session.id}><div><strong>{session.current ? "Diese Sitzung" : "Weitere Sitzung"}</strong><span>{session.user_agent || "Unbekannter Browser"}</span><small>{session.ip_address} · zuletzt aktiv {new Date(session.last_seen_at).toLocaleString()}</small></div><button className="small danger" type="button" disabled={session.current} onClick={() => void revoke(session.id)}>{session.current ? "Aktuell" : "Beenden"}</button></article>)}</div>{adminUsers.length > 0 && <div className="admin-session-control"><h3>Sessions anderer Nutzer</h3><div className="search-row"><select value={managedUserId ?? ""} onChange={event => { const id = Number(event.target.value); if (id) void inspectUser(id); }}><option value="">Nutzer auswählen …</option>{adminUsers.map(item => <option value={item.id} key={item.id}>{item.username} · {item.role}</option>)}</select></div>{managedSessions.length === 0 && managedUserId && <p className="muted">Keine aktiven Sitzungen oder keine Berechtigung.</p>}{managedSessions.map(session => <article className="session-row" key={session.id}><div><strong>{session.username}</strong><span>{session.user_agent || "Unbekannter Browser"}</span><small>{session.ip_address} · zuletzt aktiv {new Date(session.last_seen_at).toLocaleString()}</small></div><button className="small danger" type="button" onClick={() => void revokeManaged(session.user_id, session.id)}>Beenden</button></article>)}</div>}<PasswordManager /></section>;
}

function Messenger({ currentUser, initialConversationId }: { currentUser: User; initialConversationId?: number | null }) {
  type Reaction = { emoji: string; user_id: number };
  type ChatMessage = { id: number; sender_id: number; sender_username: string; body: string; created_at: string; edited_at?: string | null; reactions?: Reaction[]; pinned?: boolean; attachment?: { id: number; name: string; size: number; content_type: string } | null };
  type ConversationItem = { id: number; kind: string; title?: string; parent_supervised?: boolean; monitoring_notice?: string | null; created_at?: string };
  type ChatRequest = { id: number; conversation_id: number; sender: PublicUser; created_at: string };
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [userSearch, setUserSearch] = useState("");
  const [conversationSearch, setConversationSearch] = useState("");
  const [searchResults, setSearchResults] = useState<PublicUser[]>([]);
  const [friends, setFriends] = useState<PublicUser[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [typing, setTyping] = useState(false);
  const [hasOlder, setHasOlder] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [connectionStatus, setConnectionStatus] = useState<"connecting" | "connected" | "offline">("connecting");
  const skipAutoScroll = useRef(false);
  const [newChatOpen, setNewChatOpen] = useState(false);
  const newChatInputRef = useRef<HTMLInputElement | null>(null);
  const attachmentInputRef = useRef<HTMLInputElement | null>(null);
  const [attachmentFile, setAttachmentFile] = useState<File | null>(null);
  const [reactionPicker, setReactionPicker] = useState<number | null>(null);
  const reactionOptions = ["👍", "❤️", "😂", "😮", "😢", "🎉", "🔥", "👏", "🚀", "✅", "🤝", "💡"];
  async function loadConversations(selectFirst = true) { const items = await api<ConversationItem[]>("/api/v1/conversations"); setConversations(items); const requested = initialConversationId && items.some(item => item.id === initialConversationId) ? initialConversationId : items[0]?.id; if (selectFirst && requested) { setSelected(requested); const selectedConversation = items.find(item => item.id === requested); if (selectedConversation?.monitoring_notice) setNotice(selectedConversation.monitoring_notice); } }
  function mergeMessages(current: ChatMessage[], incoming: ChatMessage[]) {
    const byId = new Map<number, ChatMessage>();
    [...current, ...incoming].forEach(item => byId.set(item.id, item));
    return [...byId.values()].sort((left, right) => left.id - right.id);
  }
  async function loadMessages(conversationId: number, beforeId?: number) { const query = beforeId ? "?before_id=" + beforeId + "&limit=50" : "?limit=50"; const items = await api<ChatMessage[]>("/api/v1/conversations/" + conversationId + "/messages" + query); if (beforeId) { setMessages(current => mergeMessages(current, items)); setHasOlder(items.length === 50); } else { setMessages(current => mergeMessages(current, items)); setHasOlder(items.length === 50); } }
  useEffect(() => { void Promise.all([loadConversations(), api<PublicUser[]>("/api/v1/social/friends")]).then(([, friendList]) => setFriends(friendList)).catch(e => setError(e instanceof Error ? e.message : "Messenger-Daten konnten nicht geladen werden.")); }, []);
  useEffect(() => { if (newChatInputRef.current) newChatInputRef.current.placeholder = "Benutzernamen suchen …"; }, []);
  useEffect(() => { const refresh = () => { void loadConversations(false).catch(e => setError(e instanceof Error ? e.message : "Chats konnten nicht aktualisiert werden.")); void api<PublicUser[]>("/api/v1/social/friends").then(setFriends).catch(e => setError(e instanceof Error ? e.message : "Freunde konnten nicht aktualisiert werden.")); }; const timer = window.setInterval(refresh, 5000); window.addEventListener("crafthub:contacts-updated", refresh); return () => { window.clearInterval(timer); window.removeEventListener("crafthub:contacts-updated", refresh); }; }, []);
  useEffect(() => { if (!selected) { setMessages([]); setHasOlder(false); setConnectionStatus("offline"); return; } setMessages([]); setHasOlder(false); setConnectionStatus("connecting"); let closed = false; let reconnectTimer: number | undefined; let reconnectAttempt = 0; let socket: WebSocket | null = null; const protocol = window.location.protocol === "https:" ? "wss:" : "ws:"; const connect = () => { if (closed) return; setConnectionStatus("connecting"); socket = new WebSocket(protocol + "//" + window.location.host + "/api/v2/ws/conversations/" + selected); socket.onopen = () => { reconnectAttempt = 0; socket?.send(JSON.stringify({ type: "hello", version: "v2" })); }; socket.onerror = () => setConnectionStatus("offline"); socket.onclose = () => { if (closed) return; setConnectionStatus("offline"); const delay = Math.min(10000, 1000 * 2 ** reconnectAttempt); reconnectAttempt += 1; reconnectTimer = window.setTimeout(connect, delay); }; socket.onmessage = event => { try { const data = JSON.parse(event.data); if (data.type === "ready" || data.type === "pong") setConnectionStatus("connected"); if (data.type === "message" || data.type === "message_updated") setMessages(items => mergeMessages(items, [data.message])); } catch { setError("Ungültige Live-Nachricht vom Server."); } }; }; void loadMessages(selected).catch(e => setError(e instanceof Error ? e.message : "Nachrichten konnten nicht geladen werden.")); connect(); return () => { closed = true; if (reconnectTimer) window.clearTimeout(reconnectTimer); socket?.close(); }; }, [selected]);
  useEffect(() => { const element = document.querySelector<HTMLElement>(".messenger .messages"); if (!selected || !element) return; if (skipAutoScroll.current) { skipAutoScroll.current = false; return; } const scroll = () => { const current = document.querySelector<HTMLElement>(".messenger .messages"); if (current) current.scrollTo({ top: current.scrollHeight, behavior: "auto" }); }; const firstFrame = window.requestAnimationFrame(scroll); const timer = window.setTimeout(scroll, 120); return () => { window.cancelAnimationFrame(firstFrame); window.clearTimeout(timer); }; }, [selected, messages.length]);
  async function loadOlder() { if (!selected || !messages[0] || !hasOlder) return; skipAutoScroll.current = true; try { await loadMessages(selected, messages[0].id); } catch (e) { skipAutoScroll.current = false; setError(e instanceof Error ? e.message : "Ältere Nachrichten konnten nicht geladen werden."); } }
  async function searchUsers() { if (!userSearch.trim()) { setSearchResults([]); return; } try { const result = await api<PublicUser[]>("/api/v1/social/users?q=" + encodeURIComponent(userSearch.trim())); setSearchResults(result.map(({ id, username, parent_supervised }) => ({ id, username, parent_supervised })).filter(item => !friends.some(friend => friend.id === item.id))); } catch (e) { setError(e instanceof Error ? e.message : "Nutzer konnten nicht gesucht werden."); } }
  async function startConversation(userId: number) { try { const conversation = await api<{ id: number; status?: string; monitoring_notice?: string | null }>("/api/v1/conversations/private/" + userId, { method: "POST" }); await loadConversations(false); setUserSearch(""); setSearchResults([]); setNewChatOpen(false); if (conversation.status === "pending") setNotice((conversation.monitoring_notice ? conversation.monitoring_notice + " " : "") + "Chat-Anfrage gesendet. Der Empfänger muss sie zuerst bestätigen."); else { setSelected(conversation.id); setNotice(conversation.monitoring_notice || "Konversation geöffnet."); } } catch (e) { setError(e instanceof Error ? e.message : "Chat-Anfrage konnte nicht gesendet werden."); } }
  function toggleNewChat() { if (newChatOpen) { void searchUsers(); return; } setNewChatOpen(true); window.requestAnimationFrame(() => newChatInputRef.current?.focus()); }
  async function send(event: FormEvent) { event.preventDefault(); if (!selected || (!draft.trim() && !attachmentFile)) return; try { let message: ChatMessage; if (attachmentFile) { const form = new FormData(); form.append("upload", attachmentFile); if (draft.trim()) form.append("body", draft.trim()); const response = await fetch((import.meta.env.VITE_API_URL || "") + "/api/v1/conversations/" + selected + "/attachments", { method: "POST", body: form, credentials: "include" }); const data = await response.json().catch(() => ({})); if (!response.ok) throw new Error(data.detail || "Datei konnte nicht gesendet werden."); message = data as ChatMessage; } else { message = await api<ChatMessage>("/api/v1/conversations/" + selected + "/messages", { method: "POST", body: JSON.stringify({ body: draft }) }); } setMessages(items => items.some(item => item.id === message.id) ? items : [...items, message]); setDraft(""); setAttachmentFile(null); if (attachmentInputRef.current) attachmentInputRef.current.value = ""; setTyping(false); } catch (e) { setError(e instanceof Error ? e.message : "Nachricht konnte nicht gesendet werden."); } }
  async function messageAction(message: ChatMessage, action: "delete" | "pin" | "unpin") { if (!selected) return; try { await api("/api/v1/conversations/" + selected + "/messages/" + message.id + (action === "pin" || action === "unpin" ? "/pin" : ""), { method: action === "delete" ? "DELETE" : action === "pin" ? "POST" : "DELETE" }); if (action === "delete") await loadMessages(selected); else setMessages(items => items.map(item => item.id === message.id ? { ...item, pinned: action === "pin" } : item)); setNotice(action === "delete" ? "Nachricht gelöscht." : action === "pin" ? "Nachricht angeheftet." : "Anheften entfernt."); } catch (e) { setError(e instanceof Error ? e.message : "Aktion konnte nicht ausgeführt werden."); } }
  async function react(message: ChatMessage, emoji: string) { if (!selected) return; try { const updated = await api<ChatMessage>("/api/v1/conversations/" + selected + "/messages/" + message.id + "/reactions", { method: "POST", body: JSON.stringify({ emoji }) }); setMessages(items => items.map(item => item.id === message.id ? updated : item)); } catch (e) { setError(e instanceof Error ? e.message : "Reaktion konnte nicht gespeichert werden."); } }
  async function saveEdit(message: ChatMessage) { if (!selected || !editDraft.trim()) return; try { const updated = await api<ChatMessage>("/api/v1/conversations/" + selected + "/messages/" + message.id, { method: "PATCH", body: JSON.stringify({ body: editDraft }) }); setMessages(items => items.map(item => item.id === message.id ? updated : item)); setEditing(null); } catch (e) { setError(e instanceof Error ? e.message : "Nachricht konnte nicht bearbeitet werden."); } }
  const visibleConversations = conversations.filter(item => (item.title || "Chat").toLowerCase().includes(conversationSearch.toLowerCase()));
  const activeConversation = conversations.find(item => item.id === selected);
  const connectionLabel = connectionStatus === "connected" ? "Verbunden" : connectionStatus === "connecting" ? "Verbindung wird hergestellt" : "Offline";
  const groupedReactions = (reactions: Reaction[] = []) => Object.entries(reactions.reduce<Record<string, number>>((counts, reaction) => { counts[reaction.emoji] = (counts[reaction.emoji] || 0) + 1; return counts; }, {}));
  const formatFileSize = (size: number) => size >= 1024 * 1024 ? (size / (1024 * 1024)).toFixed(1) + " MB" : Math.max(1, Math.round(size / 1024)) + " KB";
  return <section className="messenger"><div className="section-head"><div><p className="eyebrow">KOMMUNIKATION</p><h2>Messenger</h2><p className="muted">Sicherer Teamchat mit Live-Nachrichten und moderierten Aktionen.</p></div><span className={connectionStatus === "connected" ? "pill active" : connectionStatus === "offline" ? "pill warning" : "pill"}><span className="connection-dot" aria-hidden="true">●</span> {connectionLabel}</span></div>{error && <p className="error" role="alert">{error}</p>}{notice && <p className="success" role="status">{notice}</p>}<div className={newChatOpen ? "new-chat open" : "new-chat"}><strong>Neue Konversation starten</strong><div className="search-row"><input ref={newChatInputRef} value={userSearch} onChange={event => setUserSearch(event.target.value)} onKeyDown={event => { if (event.key === "Escape") { setNewChatOpen(false); setUserSearch(""); setSearchResults([]); } if (event.key === "Enter") { event.preventDefault(); void searchUsers(); } }} placeholder="Benutzernamen suchen …" aria-label="Neue Konversation über Benutzername suchen" /><button type="button" aria-label={newChatOpen ? "Benutzernamen suchen" : "Neue Konversation starten"} onClick={toggleNewChat}>Suchen</button></div>{searchResults.map(user => <button className="search-result" type="button" key={user.id} onClick={() => void startConversation(user.id)}><span>◉ {user.username}</span><small>Chat starten</small></button>)}</div><div className="chat-layout"><aside className="conversation-list" aria-label="Chatliste"><div className="conversation-heading"><div><strong>Chats</strong><small>Deine Unterhaltungen</small></div><span>{conversations.length}</span></div><input className="conversation-filter" value={conversationSearch} onChange={event => setConversationSearch(event.target.value)} placeholder="Chats filtern …" aria-label="Chats filtern" />{visibleConversations.length === 0 && <p className="muted">Keine Chats vorhanden.</p>}{visibleConversations.map(item => <button type="button" className={selected === item.id ? "conversation selected" : "conversation"} key={item.id} onClick={() => setSelected(item.id)} aria-label={(item.title || "Chat") + " öffnen"}><span className="conversation-avatar">{(item.title || "C").slice(0, 1).toUpperCase()}</span><span>{item.title || "Chat"}<small>{item.kind === "GROUP" ? "Gruppe" : "Privater Chat"}</small></span></button>)}</aside><div className="chat-window">{selected ? <><div className="chat-header"><div><strong>{activeConversation?.title || "Chat"}</strong><small className={"chat-connection " + connectionStatus}><span aria-hidden="true">●</span> {connectionLabel} · {activeConversation?.kind === "GROUP" ? "Gruppenkonversation" : "Privater Chat"}</small></div><button className="small chat-options" type="button" aria-label="Chat-Aktionen" onClick={() => setNotice("Weitere Chat-Einstellungen folgen.")}>•••</button></div><div className="messages">{hasOlder && <button className="load-older" onClick={() => void loadOlder()}>Ältere Nachrichten laden</button>}{messages.length === 0 && <div className="empty-chat"><span>✦</span><strong>Dein Chat ist bereit</strong><p>Schreibe die erste Nachricht in dieser Konversation.</p></div>}{messages.map(message => <div className={message.pinned ? (message.sender_id === currentUser.id ? "message own pinned" : "message pinned") : (message.sender_id === currentUser.id ? "message own" : "message")} key={message.id}><div className="message-meta"><strong>{message.sender_username}</strong><small>{new Date(message.created_at).toLocaleString()}{message.edited_at ? " · bearbeitet" : ""}</small></div>{editing === message.id ? <div className="edit-box"><textarea value={editDraft} onChange={event => setEditDraft(event.target.value)} maxLength={10000} aria-label="Nachricht bearbeiten" /><button className="small approve" type="button" onClick={() => void saveEdit(message)}>Speichern</button> <button className="small" type="button" onClick={() => setEditing(null)}>Abbrechen</button></div> : <>{message.body && <p>{message.body}</p>}{message.attachment && <a className="message-attachment" href={(import.meta.env.VITE_API_URL || "") + "/api/v1/files/" + message.attachment.id + "/download"} target="_blank" rel="noreferrer"><span className="message-attachment-icon" aria-hidden="true">↗</span><span><strong>{message.attachment.name}</strong><small>{formatFileSize(message.attachment.size)} · Datei öffnen</small></span></a>}<div className="message-actions"><div className="message-reaction-control"><button className="message-action-icon emoji-trigger" type="button" aria-label="Emoji-Reaktion hinzufügen" aria-expanded={reactionPicker === message.id} title="Mit Emoji reagieren" onClick={() => setReactionPicker(reactionPicker === message.id ? null : message.id)}>☺</button>{reactionPicker === message.id && <div className="emoji-picker" role="menu" aria-label="Emoji auswählen">{reactionOptions.map(emoji => <button type="button" role="menuitem" key={emoji} aria-label={emoji} onClick={() => { setReactionPicker(null); void react(message, emoji); }}>{emoji}</button>)}</div>}</div><div className="message-action-tools">{message.sender_id === currentUser.id && <button className="message-action-icon" type="button" aria-label="Nachricht bearbeiten" title="Bearbeiten" onClick={() => { setEditing(message.id); setEditDraft(message.body); }}>✎</button>}<button className={message.pinned ? "message-action-icon active" : "message-action-icon"} type="button" aria-label={message.pinned ? "Anheften lösen" : "Nachricht anheften"} title={message.pinned ? "Pin lösen" : "Anheften"} onClick={() => void messageAction(message, message.pinned ? "unpin" : "pin")}>📌</button>{(message.sender_id === currentUser.id || currentUser.role === "OWNER" || currentUser.role === "ADMIN") && <button className="message-action-icon danger" type="button" aria-label="Nachricht löschen" title="Löschen" onClick={() => void messageAction(message, "delete")}>🗑</button>}</div></div>{groupedReactions(message.reactions).length > 0 && <div className="reactions">{groupedReactions(message.reactions).map(([emoji, count]) => <span className="reaction-pill" key={emoji}><b>{emoji}</b>{count > 1 && <sup>{count}</sup>}</span>)}</div>}</>}</div>)}</div><div className="typing-line">{typing ? "Du schreibst …" : connectionStatus === "connected" ? "Sicher verbunden" : "Keine Live-Verbindung"}</div><form className="message-form" onSubmit={send}><input ref={attachmentInputRef} className="message-file-input" type="file" accept=".jar,.zip,.rar,.java,.json,.yaml,.yml,.txt,.md,.png,.jpg,.jpeg,.webp,.pdf" aria-label="Datei an Nachricht anhängen" onChange={event => setAttachmentFile(event.target.files?.[0] || null)} />{attachmentFile && <div className="attachment-draft"><span>📎 {attachmentFile.name}</span><button type="button" onClick={() => { setAttachmentFile(null); if (attachmentInputRef.current) attachmentInputRef.current.value = ""; }} aria-label="Dateianhang entfernen">×</button></div>}<button className="attach-button" type="button" aria-label="Datei anhängen" title="Datei anhängen" onClick={() => attachmentInputRef.current?.click()}>📎</button><textarea value={draft} onChange={event => { setDraft(event.target.value); setTyping(event.target.value.length > 0); }} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(event); } }} placeholder="Nachricht schreiben … · Enter zum Senden · Shift+Enter für neue Zeile" aria-label="Nachricht schreiben" maxLength={10000} /><button type="submit" disabled={!draft.trim() && !attachmentFile}>Senden&nbsp;↗</button></form></> : <div className="chat-placeholder"><span>✦</span><h3>Wähle einen Chat</h3><p>Starte oben eine neue Konversation oder wähle einen bestehenden Chat aus.</p></div>}</div></div></section>;
}

function FilesView() {
  const [files, setFiles] = useState<{ id: number; name: string; size: number; content_type: string; created_at: string }[]>([]);
  const [error, setError] = useState("");
  async function load() { try { setFiles(await api<typeof files>("/api/v1/files")); } catch (e) { setError(e instanceof Error ? e.message : "Dateien konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function remove(file: typeof files[number]) { if (!window.confirm("Diese Datei endgültig vom Server löschen?")) return; try { await api("/api/v1/files/" + file.id, { method: "DELETE" }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Datei konnte nicht gelöscht werden."); } }
  async function upload(event: FormEvent<HTMLFormElement>) { event.preventDefault(); const uploadForm = event.currentTarget; const input = uploadForm.elements.namedItem("file"); if (!(input instanceof HTMLInputElement) || !input.files?.[0]) return; const form = new FormData(); form.append("upload", input.files[0]); try { const response = await fetch((import.meta.env.VITE_API_URL || "") + "/api/v1/files", { method: "POST", body: form, credentials: "include" }); if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(data.detail || "Upload fehlgeschlagen."); } uploadForm.reset(); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Upload fehlgeschlagen."); } }
  return <section className="files-view"><div className="section-head"><div><p className="eyebrow">PRIVATE STORAGE</p><h2>Dateien</h2></div><span className="pill">5 GB persönlicher Speicher</span></div><form className="upload-form" onSubmit={upload}><input name="file" type="file" accept=".jar,.zip,.rar,.java,.json,.yaml,.yml,.txt,.md,.png,.jpg,.jpeg,.webp,.pdf" required /><button type="submit">Hochladen</button></form>{error && <p className="error">{error}</p>}<div className="table-wrap"><table><thead><tr><th>Datei</th><th>Größe</th><th>Hochgeladen</th><th>Aktion</th></tr></thead><tbody>{files.map(file => <tr key={file.id}><td>{file.name}</td><td>{file.size >= 1024 * 1024 ? (file.size / (1024 * 1024)).toFixed(1) + " MB" : Math.round(file.size / 1024) + " KB"}</td><td>{new Date(file.created_at).toLocaleString()}</td><td><a className="small" href={(import.meta.env.VITE_API_URL || "") + "/api/v1/files/" + file.id + "/download"}>Download</a> <button className="small danger" onClick={() => void remove(file)}>Löschen</button></td></tr>)}{files.length === 0 && <tr><td colSpan={4}>Noch keine Dateien hochgeladen.</td></tr>}</tbody></table></div></section>;
}

function ProjectsView() {
  const [projects, setProjects] = useState<{ id: number; name: string; description: string; visibility: string; role: string | null }[]>([]);
  const [invitations, setInvitations] = useState<{ id: number; project_id: number; project_name: string | null; inviter_username: string | null; role: string; status: string; parent_review_status?: string }[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [members, setMembers] = useState<{ user_id: number; username: string | null; email?: never; project_role: string; created_at: string }[]>([]);
  const [memberUserId, setMemberUserId] = useState("");
  const [memberRole, setMemberRole] = useState("DEVELOPER");
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function load() { try { const [projectData, invitationData] = await Promise.all([api<typeof projects>("/api/v1/projects"), api<typeof invitations>("/api/v1/projects/invitations")]); setProjects(projectData); setInvitations(invitationData); } catch (e) { setError(e instanceof Error ? e.message : "Projekte konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function create(event: FormEvent) { event.preventDefault(); try { await api("/api/v1/projects", { method: "POST", body: JSON.stringify({ name, description: "", visibility: "PRIVATE" }) }); setName(""); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Projekt konnte nicht erstellt werden."); } }
  async function openProject(id: number) { try { setSelectedProjectId(id); setMembers(await api<typeof members>("/api/v1/projects/" + id + "/members")); } catch (e) { setError(e instanceof Error ? e.message : "Projektmitglieder konnten nicht geladen werden."); } }
  async function addMember(event: FormEvent) { event.preventDefault(); if (!selectedProjectId || !memberUserId) return; try { await api("/api/v1/projects/" + selectedProjectId + "/invitations", { method: "POST", body: JSON.stringify({ user_id: Number(memberUserId), role: memberRole }) }); setMemberUserId(""); setNotice("Projekteinladung wurde gesendet."); await openProject(selectedProjectId); } catch (e) { setError(e instanceof Error ? e.message : "Projekteinladung konnte nicht gesendet werden."); } }
  async function changeMemberRole(member: typeof members[number], role: string) { if (!selectedProjectId) return; try { await api("/api/v1/projects/" + selectedProjectId + "/members/" + member.user_id, { method: "PATCH", body: JSON.stringify({ role }) }); await openProject(selectedProjectId); } catch (e) { setError(e instanceof Error ? e.message : "Projektrolle konnte nicht geändert werden."); } }
  async function removeMember(member: typeof members[number]) { if (!selectedProjectId || !window.confirm("Dieses Mitglied wirklich aus dem Projekt entfernen?")) return; try { await api("/api/v1/projects/" + selectedProjectId + "/members/" + member.user_id, { method: "DELETE" }); await openProject(selectedProjectId); } catch (e) { setError(e instanceof Error ? e.message : "Mitglied konnte nicht entfernt werden."); } }
  async function decideInvitation(id: number, action: "accept" | "reject") { try { await api("/api/v1/projects/invitations/" + id + "/" + action, { method: "POST" }); setNotice(action === "accept" ? "Projekteinladung angenommen." : "Projekteinladung abgelehnt."); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Einladung konnte nicht bearbeitet werden."); } }
  const selectedProject = projects.find(project => project.id === selectedProjectId);
  const canManageMembers = selectedProject?.role === "OWNER" || selectedProject?.role === "ADMIN";
  return <section className="projects-view"><div className="section-head"><div><p className="eyebrow">MINECRAFT DEVELOPMENT</p><h2>Projekte</h2></div><span className="pill">Privat als Standard</span></div><form className="upload-form" onSubmit={create}><input value={name} onChange={event => setName(event.target.value)} placeholder="Neues Projekt" minLength={2} required /><button type="submit">Projekt erstellen</button></form>{error && <p className="error">{error}</p>}{notice && <p className="success">{notice}</p>}{invitations.filter(invitation => invitation.status === "PENDING").length > 0 && <article className="project-invitations"><h3>Projekteinladungen</h3>{invitations.filter(invitation => invitation.status === "PENDING").map(invitation => <div className="member-row" key={invitation.id}><div><strong>{invitation.project_name || "Projekt"}</strong><small>{invitation.inviter_username || "Nutzer"} lädt dich als {invitation.role} ein.</small></div><span><button className="small approve" onClick={() => void decideInvitation(invitation.id, "accept")}>Annehmen</button> <button className="small danger" onClick={() => void decideInvitation(invitation.id, "reject")}>Ablehnen</button></span></div>)}</article>}<div className="project-grid">{projects.map(project => <article className="project-card" key={project.id}><span className="label">{project.visibility}</span><h3>{project.name}</h3><p>{project.description || "Noch keine Beschreibung."}</p><small>Rolle: {project.role || "öffentlich"}</small><button className="small" onClick={() => void openProject(project.id)}>Mitglieder öffnen</button></article>)}{projects.length === 0 && <p className="muted">Noch keine sichtbaren Projekte.</p>}</div>{selectedProject && <article className="project-members"><div className="section-head"><div><p className="eyebrow">PROJEKTTEAM</p><h3>{selectedProject.name}</h3></div><button className="small" type="button" onClick={() => setSelectedProjectId(null)}>Schließen</button></div>{canManageMembers && <form className="member-form" onSubmit={addMember}><input value={memberUserId} onChange={event => setMemberUserId(event.target.value)} placeholder="Nutzer-ID" inputMode="numeric" required /><select value={memberRole} onChange={event => setMemberRole(event.target.value)}><option>DEVELOPER</option><option>ADMIN</option><option>VIEWER</option></select><button type="submit">Einladung senden</button></form>}<div className="member-list">{members.map(member => <div className="member-row" key={member.user_id}><div><strong>{member.username || member.email || "Nutzer #" + member.user_id}</strong><small>{member.email || ""} · {member.project_role}</small></div>{canManageMembers && member.project_role !== "OWNER" && <span><select value={member.project_role} onChange={event => void changeMemberRole(member, event.target.value)}><option>DEVELOPER</option><option>ADMIN</option><option>VIEWER</option></select><button className="small danger" onClick={() => void removeMember(member)}>Entfernen</button></span>}</div>)}{members.length === 0 && <p className="muted">Keine Projektmitglieder.</p>}</div></article>}</section>;
}


type WorkspaceItem = { id: number; name: string; profile: string; status: string; runtime_provider: string; gateway_ready: boolean; gateway_path: string | null; owner: { id: number; username: string } | null; project_id: number | null; task_id: number | null; resource_policy: Record<string, number>; failure_reason: string | null; created_at: string; updated_at: string };
type RuntimeCapability = { provider: string; configured: boolean; ready: boolean; isolated: boolean; worker_verified: boolean; isolation_attested: boolean; gateway_ready: boolean; gateway_origin: string | null; reason: string };

const developerStatusLabels: Record<string, string> = { REQUESTED: "Angefordert", QUEUED: "Wartet", PROVISIONING: "Wird vorbereitet", STARTING: "Wird gestartet", RUNNING: "Bereit", IDLE: "Inaktiv", STOPPED: "Gestoppt", FAILED: "Fehler", QUARANTINED: "Isoliert", OPEN: "Offen", IN_PROGRESS: "In Bearbeitung", FIXED: "Behoben", CLOSED: "Geschlossen" };
const developerStatusLabel = (status: string) => developerStatusLabels[status] || status;

function WorkspacePanel() {
    const [workspaces, setWorkspaces] = useState<WorkspaceItem[]>([]);
    const [runtime, setRuntime] = useState<RuntimeCapability | null>(null);
    const [name, setName] = useState("");
    const [profile, setProfile] = useState("FULL_STACK");
    const [error, setError] = useState("");
    async function load() {
        try {
            const [workspaceData, runtimeData] = await Promise.all([
                api<WorkspaceItem[]>("/api/v1/workspaces"),
                api<RuntimeCapability>("/api/v1/workspaces/runtime/capability"),
            ]);
            setWorkspaces(workspaceData);
            setRuntime(runtimeData);
        }
        catch (e) { setError(e instanceof Error ? e.message : "Workspaces konnten nicht geladen werden."); }
    }
    useEffect(() => { void load(); }, []);
    async function create(event: FormEvent) {
        event.preventDefault(); setError("");
        try { await api("/api/v1/workspaces", { method: "POST", body: JSON.stringify({ name, profile }) }); setName(""); await load(); }
        catch (e) { setError(e instanceof Error ? e.message : "Workspace konnte nicht erstellt werden."); }
    }
    const nextStatus: Record<string, string> = { REQUESTED: "QUEUED", STOPPED: "QUEUED", RUNNING: "IDLE", IDLE: "RUNNING" };
    async function transition(workspace: WorkspaceItem) {
        const status = nextStatus[workspace.status]; if (!status) return;
        try { await api("/api/v1/workspaces/" + workspace.id + "/transition", { method: "POST", body: JSON.stringify({ status }) }); await load(); }
        catch (e) { setError(e instanceof Error ? e.message : "Workspace-Status konnte nicht geändert werden."); }
    }
    async function openStudio(workspace: WorkspaceItem) {
        setError("");
        try {
            const session = await api<{ gateway_path: string }>("/api/v1/workspaces/" + workspace.id + "/gateway/session", { method: "POST" });
            window.open(session.gateway_path, "_blank", "noopener,noreferrer");
        }
        catch (e) { setError(e instanceof Error ? e.message : "Code Studio konnte nicht geöffnet werden."); }
    }
    const runtimeLabel = runtime?.ready ? "Runtime bereit" : "Runtime nicht bereit";
    return <section className="workspace-panel" id="developer-workspaces"><div className="section-head"><div><p className="eyebrow">CODE STUDIO · WORKSPACES</p><h3>Entwicklungsumgebungen</h3></div><span className={runtime?.ready ? "pill" : "pill warning"}>{runtimeLabel}</span></div><p className="muted">Workspaces werden serverseitig kontrolliert. Die browserbasierte VS-Code-IDE wird erst über das authentifizierte Gateway geöffnet.</p>{runtime && !runtime.ready && <p className="warning-text">{runtime.reason}</p>}{error && <p className="error">{error}</p>}<form className="workspace-form" onSubmit={create}><input value={name} onChange={event => setName(event.target.value)} placeholder="Workspace-Name" minLength={3} required aria-label="Workspace-Name" /><select value={profile} onChange={event => setProfile(event.target.value)} aria-label="Entwicklungsprofil"><option value="FULL_STACK">Full-Stack</option><option value="PYTHON_FASTAPI">Python / FastAPI</option><option value="REACT_TYPESCRIPT">React / TypeScript</option><option value="MINECRAFT">Minecraft</option><option value="DATABASE">Datenbank</option><option value="DEVOPS">DevOps</option><option value="TESTING">Testing</option></select><button type="submit">Workspace anfordern</button></form><div className="workspace-list">{workspaces.length === 0 && <p className="muted">Noch keine Workspaces.</p>}{workspaces.map(workspace => <article className="workspace-row" key={workspace.id}><div><strong>{workspace.name}</strong><small>{workspace.profile} · {workspace.owner?.username || "Nutzer"} · {workspace.runtime_provider}</small><span className={workspace.status === "RUNNING" ? "status active" : "status"}>{developerStatusLabel(workspace.status)}</span>{["QUEUED", "PROVISIONING", "STARTING"].includes(workspace.status) && !runtime?.ready && <small className="warning-text">Runtime wartet: {runtime?.reason || "Noch nicht bereit."}</small>}{workspace.failure_reason && <small className="error">{workspace.failure_reason}</small>}</div><div className="workspace-actions"><button className="small" type="button" disabled={!nextStatus[workspace.status]} onClick={() => void transition(workspace)}>{workspace.status === "RUNNING" ? "Pausieren" : workspace.status === "IDLE" ? "Fortsetzen" : nextStatus[workspace.status] ? "Weiter" : "Runtime wartet"}</button><button className="small" type="button" disabled={!workspace.gateway_ready} onClick={() => void openStudio(workspace)}>Code Studio</button></div></article>)}</div></section>;
}

function DeveloperView({ currentUser }: { currentUser: User }) {
    const [bugs, setBugs] = useState<{
        id: number;
        title: string;
        description: string;
        status: string;
        reporter: string | null;
    }[]>([]);

    const [title, setTitle] = useState("");
    const [description, setDescription] = useState("");
    const [error, setError] = useState("");
    const [developerTab, setDeveloperTab] = useState<"overview" | "errors" | "workspaces" | "center">("overview");

    async function load() {
        try {
            setBugs(
                await api<typeof bugs>("/api/v1/developer/bugs")
            );
        } catch (e) {
            setError(
                e instanceof Error
                    ? e.message
                    : "Fehlerberichte konnten nicht geladen werden."
            );
        }
    }

    useEffect(() => {
        void load();
    }, []);

    async function create(event: FormEvent) {
        event.preventDefault();

        try {
            await api("/api/v1/developer/bugs", {
                method: "POST",
                body: JSON.stringify({ title, description }),
            });

            setTitle("");
            setDescription("");

            await load();
        } catch (e) {
            setError(
                e instanceof Error
                    ? e.message
                    : "Fehlerbericht konnte nicht erstellt werden."
            );
        }
    }

    async function setStatus(id: number, status: string) {
        try {
            await api("/api/v1/developer/bugs/" + id + "/status", {
                method: "PATCH",
                body: JSON.stringify({ status }),
            });

            await load();
        } catch (e) {
            setError(
                e instanceof Error
                    ? e.message
                    : "Status konnte nicht geändert werden."
            );
        }
    }


    async function deleteBug(id: number) {
        const confirmed = window.confirm(
            "Möchtest du diesen BugReport wirklich endgültig löschen?"
        );

        if (!confirmed) return;

        try {
            await api("/api/v1/developer/bugs/" + id, {
                method: "DELETE",
            });

            await load();
        } catch (e) {
            setError(
                e instanceof Error
                    ? e.message
                    : "BugReport konnte nicht gelöscht werden."
            );
        }
    }


    return (
        <section className="developer-view">

            <div className="developer-hero">
                <div><p className="eyebrow">MINECRAFT · ENTWICKLUNG</p><h2>Entwicklerbereich</h2><p className="muted">Workspaces, Aufgaben, Skills und Fehlerberichte in einem fokussierten Arbeitsbereich.</p></div>
                <div className="developer-hero-side"><span className="pill">{currentUser.role}</span><small>Serverseitig geschützt</small></div>
            </div>
            <div className="developer-metrics"><div><span className="developer-metric-icon" aria-hidden="true">⌁</span><strong>{bugs.length}</strong><small>Fehlerberichte</small></div><div><span className="developer-metric-icon" aria-hidden="true">&lt;/&gt;</span><strong>Code</strong><small>Studio & Workspaces</small></div><div><span className="developer-metric-icon" aria-hidden="true">✓</span><strong>Team</strong><small>Review-Workflow</small></div></div>
            <nav className="developer-area-tabs" aria-label="Entwicklerbereiche"><button type="button" className={developerTab === "overview" ? "developer-area-tab active" : "developer-area-tab"} onClick={() => setDeveloperTab("overview")}>Übersicht</button><button type="button" className={developerTab === "errors" ? "developer-area-tab active" : "developer-area-tab"} onClick={() => setDeveloperTab("errors")}>Fehlerberichte <span>{bugs.length}</span></button><button type="button" className={developerTab === "workspaces" ? "developer-area-tab active" : "developer-area-tab"} onClick={() => setDeveloperTab("workspaces")}>Workspaces</button><button type="button" className={developerTab === "center" ? "developer-area-tab active" : "developer-area-tab"} onClick={() => setDeveloperTab("center")}>Profil & Workflow</button></nav>
            {developerTab === "overview" && <article className="developer-overview-panel"><div><p className="eyebrow">SCHNELLZUGRIFF</p><h3>Woran möchtest du arbeiten?</h3><p className="muted">Öffne nur den Bereich, den du gerade brauchst. Deine Arbeitsfläche bleibt dadurch kompakt.</p></div><div className="developer-quick-actions"><button type="button" onClick={() => setDeveloperTab("errors")}><span aria-hidden="true">⌁</span><strong>Fehlerbericht melden</strong><small>Problem dokumentieren und Status verfolgen</small><b aria-hidden="true">→</b></button><button type="button" onClick={() => setDeveloperTab("workspaces")}><span aria-hidden="true">&lt;/&gt;</span><strong>Code Studio öffnen</strong><small>Entwicklungsumgebungen verwalten</small><b aria-hidden="true">→</b></button><button type="button" onClick={() => setDeveloperTab("center")}><span aria-hidden="true">◎</span><strong>Profil & Aufgaben</strong><small>Skills, Aufgaben und Reviews bearbeiten</small><b aria-hidden="true">→</b></button></div></article>}
            {developerTab === "errors" && <article className="developer-error-panel">
              <div className="developer-section-heading"><div><p className="eyebrow">ERROR CENTER</p><h3>Fehlerbericht erstellen</h3><p className="muted">Dokumentiere Probleme mit reproduzierbaren Schritten, damit sie schneller gelöst werden können.</p></div><span className="status active">{bugs.length} offen</span></div>


            <form className="bug-form" onSubmit={create}>
                <input
                    value={title}
                    onChange={event => setTitle(event.target.value)}
                    placeholder="Fehlertitel"
                    minLength={3}
                    required
                />

                <textarea
                    value={description}
                    onChange={event => setDescription(event.target.value)}
                    placeholder="Beschreibung und Reproduktionsschritte"
                    required
                />

                <button type="submit">
                    Fehler melden
                </button>
            </form>


            {error && (
                <p className="error">{error}</p>
            )}


            <div className="table-wrap">
                <table>

                    <thead>
                        <tr>
                            <th>Titel</th>
                            <th>Status</th>
                            <th>Reporter</th>
                            <th>Aktion</th>
                        </tr>
                    </thead>


                    <tbody>
                        {bugs.map(bug => (
                            <tr key={bug.id}>

                                <td>{bug.title}</td>

                                <td>
                                    <span className="status active">
                                        {developerStatusLabel(bug.status)}
                                    </span>
                                </td>

                                <td>{bug.reporter}</td>

                                <td>
                                    <select
                                        value={bug.status}
                                        onChange={event =>
                                            void setStatus(
                                                bug.id,
                                                event.target.value
                                            )
                                        }
                                    >
                                        <option>OPEN</option>
                                        <option>IN_PROGRESS</option>
                                        <option>FIXED</option>
                                        <option>CLOSED</option>
                                    </select>

                                    <button
                                        className="small danger"
                                        onClick={() => void deleteBug(bug.id)}
                                    >
                                      Löschen
                                    </button>
                                </td>

                            </tr>
                        ))}


                        {bugs.length === 0 && (
                            <tr>
                                <td colSpan={4}>
                                    Noch keine Fehlerberichte.
                                </td>
                            </tr>
                        )}

                    </tbody>
                </table>
            </div>
            </article>}

            {developerTab === "workspaces" && <WorkspacePanel />}
            {developerTab === "center" && <DeveloperCenterPanel currentUser={currentUser} />}
        </section>
    );
}


type CenterSkill = { id: number; slug: string; name: string; description: string; category_id: number | null };
type CenterProfile = { display_name: string | null; bio: string | null; timezone: string | null; github_username: string | null; availability: string };
type CenterTask = { id: number; title: string; description: string; status: string; priority: number; project_id: number | null; project: { id: number; name: string; slug: string } | null; creator: { id: number; username: string } | null; assignee: { id: number; username: string } | null; due_at: string | null };
type CenterTaskDetail = CenterTask & { comments: { id: number; author: string | null; body: string; created_at: string }[]; history: { id: number; actor_id: number; action: string; details: string | null; created_at: string }[]; approvals: { id: number; requester_id: number; reviewer_id: number | null; status: string; comment: string; created_at: string; decided_at: string | null }[] };
type TaskSuggestion = { user_id: number; username: string; role: string; availability: string; verified_skill_level: number; open_tasks: number; score: number; eligible: boolean; reasons: string[] };
type CenterSkillRequest = { id: number; skill_name: string; username: string; requested_level: number; message: string; status: string };
type CenterPermission = { code: string; name: string; description: string };
type CenterGrant = { id: number; user_id: number; username: string; permission_code: string; project_id: number | null; expires_at: string | null; revoked_at: string | null };
type CenterAudit = { id: number; actor_id: number | null; action: string; target_type: string; target_id: string | null; details: string | null; created_at: string };
type CenterAdminUser = { id: number; username: string; email: string; role: string; is_active?: boolean };
type CenterProject = { id: number; name: string; slug: string; role: string | null; visibility: string };

function DeveloperCenterPanel({ currentUser }: { currentUser: User }) {
  const isReviewer = currentUser.role === "OWNER" || currentUser.role === "ADMIN";
  const isOwner = currentUser.role === "OWNER";
  const [profile, setProfile] = useState<CenterProfile>({ display_name: "", bio: "", timezone: "", github_username: "", availability: "AVAILABLE" });
  const [skills, setSkills] = useState<CenterSkill[]>([]);
  const [mySkills, setMySkills] = useState<{ skill_id: number; name: string; level: number; verified: boolean }[]>([]);
  const [requests, setRequests] = useState<CenterSkillRequest[]>([]);
  const [tasks, setTasks] = useState<CenterTask[]>([]);
  const [selectedTask, setSelectedTask] = useState<CenterTaskDetail | null>(null);
  const [suggestions, setSuggestions] = useState<TaskSuggestion[]>([]);
  const [selectedAssignee, setSelectedAssignee] = useState("");
  const [taskComment, setTaskComment] = useState("");
  const [projects, setProjects] = useState<CenterProject[]>([]);
  const [adminUsers, setAdminUsers] = useState<CenterAdminUser[]>([]);
  const [permissionCatalog, setPermissionCatalog] = useState<CenterPermission[]>([]);
  const [grants, setGrants] = useState<CenterGrant[]>([]);
  const [auditEntries, setAuditEntries] = useState<CenterAudit[]>([]);
  const [skillId, setSkillId] = useState("");
  const [requestedLevel, setRequestedLevel] = useState("1");
  const [requestMessage, setRequestMessage] = useState("");
  const [taskTitle, setTaskTitle] = useState("");
  const [taskDescription, setTaskDescription] = useState("");
  const [projectId, setProjectId] = useState("");
  const [projectFilter, setProjectFilter] = useState("");
  const [grantUserId, setGrantUserId] = useState("");
  const [grantCode, setGrantCode] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [centerTab, setCenterTab] = useState<"profile" | "tasks" | "reviews">("profile");

  async function load() {
    try {
      const [profileData, skillData, mySkillData, taskData, requestData, projectData] = await Promise.all([
        api<CenterProfile>("/api/v1/developer-center/profile"),
        api<CenterSkill[]>("/api/v1/developer-center/skills"),
        api<typeof mySkills>("/api/v1/developer-center/skills/me"),
        api<CenterTask[]>("/api/v1/developer-center/tasks"),
        api<CenterSkillRequest[]>("/api/v1/developer-center/skill-requests" + (isReviewer ? "?all=true" : "")),
        api<CenterProject[]>("/api/v1/projects"),
      ]);
      setProfile(profileData); setSkills(skillData); setMySkills(mySkillData); setTasks(taskData); setRequests(requestData); setProjects(projectData);
      if (isReviewer) setAuditEntries(await api<CenterAudit[]>("/api/v1/developer-center/audit"));
      if (isOwner) {
        const [userData, permissionData, grantData] = await Promise.all([
          api<CenterAdminUser[]>("/api/v1/admin/users"),
          api<CenterPermission[]>("/api/v1/developer-center/permissions/catalog"),
          api<CenterGrant[]>("/api/v1/developer-center/permissions/grants"),
        ]);
        setAdminUsers(userData); setPermissionCatalog(permissionData); setGrants(grantData);
        if (!grantCode && permissionData[0]) setGrantCode(permissionData[0].code);
      }
    } catch (e) { setError(e instanceof Error ? e.message : "Developer-Center-Daten konnten nicht geladen werden."); }
  }

  useEffect(() => { void load(); }, []);

  async function saveProfile(event: FormEvent) {
    event.preventDefault();
    try { await api("/api/v1/developer-center/profile", { method: "PATCH", body: JSON.stringify(profile) }); setNotice("Profil gespeichert."); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Profil konnte nicht gespeichert werden."); }
  }

  async function requestSkill(event: FormEvent) {
    event.preventDefault();
    if (!skillId) return;
    try { await api("/api/v1/developer-center/skill-requests", { method: "POST", body: JSON.stringify({ skill_id: Number(skillId), requested_level: Number(requestedLevel), message: requestMessage }) }); setRequestMessage(""); setNotice("Skill-Antrag wurde eingereicht."); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Skill-Antrag konnte nicht erstellt werden."); }
  }

  async function createTask(event: FormEvent) {
    event.preventDefault();
    try { await api("/api/v1/developer-center/tasks", { method: "POST", body: JSON.stringify({ title: taskTitle, description: taskDescription, project_id: projectId ? Number(projectId) : null }) }); setTaskTitle(""); setTaskDescription(""); setProjectId(""); setNotice("Aufgabe wurde erstellt."); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Aufgabe konnte nicht erstellt werden."); }
  }

  async function setTaskStatus(id: number, status: string) {
    try { await api("/api/v1/developer-center/tasks/" + id + "/status", { method: "PATCH", body: JSON.stringify({ status }) }); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Aufgabenstatus konnte nicht geändert werden."); }
  }

  async function decideSkill(id: number, action: "approve" | "reject") {
    try { await api("/api/v1/developer-center/skill-requests/" + id + "/" + action, { method: "POST" }); setNotice(action === "approve" ? "Skill freigegeben." : "Skill-Antrag abgelehnt."); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Skill-Antrag konnte nicht bearbeitet werden."); }
  }

  async function grantPermission(event: FormEvent) {
    event.preventDefault();
    if (!grantUserId || !grantCode) return;
    try { await api("/api/v1/developer-center/permissions/grants", { method: "POST", body: JSON.stringify({ user_id: Number(grantUserId), permission_code: grantCode }) }); setNotice("Berechtigung vergeben."); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Berechtigung konnte nicht vergeben werden."); }
  }

  async function revokePermission(id: number) {
    if (!window.confirm("Diese Berechtigung wirklich widerrufen?")) return;
    try { await api("/api/v1/developer-center/permissions/grants/" + id, { method: "DELETE" }); setNotice("Berechtigung widerrufen."); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Berechtigung konnte nicht widerrufen werden."); }
  }

  async function deleteTask(id: number) {
    if (!window.confirm("Diese Aufgabe wirklich löschen?")) return;
    try { await api("/api/v1/developer-center/tasks/" + id, { method: "DELETE" }); setNotice("Aufgabe gelöscht."); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Aufgabe konnte nicht gelöscht werden."); }
  }

  async function openTask(id: number) {
    try { const detail = await api<CenterTaskDetail>("/api/v1/developer-center/tasks/" + id); setSelectedTask(detail); setSelectedAssignee(detail.assignee?.id ? String(detail.assignee.id) : ""); if (isReviewer) setSuggestions(await api<TaskSuggestion[]>("/api/v1/developer-center/task-assignment-suggestions" + (detail.project_id ? "?project_id=" + detail.project_id : ""))); }
    catch (e) { setError(e instanceof Error ? e.message : "Aufgabe konnte nicht geladen werden."); }
  }

  async function addTaskComment(event: FormEvent) {
    event.preventDefault();
    if (!selectedTask || !taskComment.trim()) return;
    try { await api("/api/v1/developer-center/tasks/" + selectedTask.id + "/comments", { method: "POST", body: JSON.stringify({ body: taskComment }) }); setTaskComment(""); await openTask(selectedTask.id); }
    catch (e) { setError(e instanceof Error ? e.message : "Kommentar konnte nicht gespeichert werden."); }
  }

  async function assignSelectedTask() {
    if (!selectedTask || !selectedAssignee) return;
    try { await api("/api/v1/developer-center/tasks/" + selectedTask.id + "/assign", { method: "POST", body: JSON.stringify({ user_id: Number(selectedAssignee) }) }); setNotice("Aufgabe wurde zugewiesen."); await openTask(selectedTask.id); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Aufgabe konnte nicht zugewiesen werden."); }
  }

  async function submitReview() {
    if (!selectedTask) return;
    try { await api("/api/v1/developer-center/tasks/" + selectedTask.id + "/submit-review", { method: "POST" }); setNotice("Aufgabe wurde zur Prüfung eingereicht."); await openTask(selectedTask.id); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Aufgabe konnte nicht eingereicht werden."); }
  }

  async function decideApproval(approvalId: number, action: "approve" | "reject") {
    if (!selectedTask) return;
    try { await api("/api/v1/developer-center/tasks/" + selectedTask.id + "/approvals/" + approvalId + "/" + action, { method: "POST", body: JSON.stringify({ comment: "" }) }); setNotice(action === "approve" ? "Aufgabe freigegeben." : "Aufgabe zurückgewiesen."); await openTask(selectedTask.id); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Aufgabenprüfung konnte nicht abgeschlossen werden."); }
  }

  return <section className="developer-center" data-center-tab={centerTab}><nav className="developer-center-tabs" aria-label="Profil und Workflow"><button type="button" className={centerTab === "profile" ? "developer-center-tab active" : "developer-center-tab"} onClick={() => setCenterTab("profile")}>Profil & Skills</button><button type="button" className={centerTab === "tasks" ? "developer-center-tab active" : "developer-center-tab"} onClick={() => setCenterTab("tasks")}>Meine Aufgaben</button>{isReviewer && <button type="button" className={centerTab === "reviews" ? "developer-center-tab active" : "developer-center-tab"} onClick={() => setCenterTab("reviews")}>Reviews & Rechte</button>}</nav><div className="section-head"><div><p className="eyebrow">DEVELOPER COMMAND CENTER</p><h2>Entwicklerprofil & Workflow</h2><p className="muted">Rollenbasierte Skills, Aufgaben und Freigaben mit serverseitiger Prüfung.</p></div><span className="pill">{currentUser.role}</span></div>{error && <p className="error">{error}</p>}{notice && <p className="success">{notice}</p>}<div className="developer-center-grid"><article className="developer-center-card"><h3>Mein Profil</h3><form className="center-form" onSubmit={saveProfile}><input value={profile.display_name || ""} onChange={event => setProfile({ ...profile, display_name: event.target.value })} placeholder="Anzeigename" /><input value={profile.github_username || ""} onChange={event => setProfile({ ...profile, github_username: event.target.value })} placeholder="GitHub-Benutzername" /><input value={profile.timezone || ""} onChange={event => setProfile({ ...profile, timezone: event.target.value })} placeholder="Zeitzone, z. B. Europe/Berlin" /><select value={profile.availability} onChange={event => setProfile({ ...profile, availability: event.target.value })}><option value="AVAILABLE">Verfügbar</option><option value="BUSY">Beschäftigt</option><option value="AWAY">Abwesend</option></select><textarea value={profile.bio || ""} onChange={event => setProfile({ ...profile, bio: event.target.value })} placeholder="Kurzprofil" maxLength={4000} /><button type="submit">Profil speichern</button></form></article><article className="developer-center-card"><h3>Skills</h3><form className="center-form" onSubmit={requestSkill}><select value={skillId} onChange={event => setSkillId(event.target.value)} required><option value="">Skill auswählen …</option>{skills.map(skill => <option key={skill.id} value={skill.id}>{skill.name}</option>)}</select><select value={requestedLevel} onChange={event => setRequestedLevel(event.target.value)}><option value="1">Level 1 · Basis</option><option value="2">Level 2 · Fortgeschritten</option><option value="3">Level 3 · Sicher</option><option value="4">Level 4 · Senior</option><option value="5">Level 5 · Spezialist</option></select><textarea value={requestMessage} onChange={event => setRequestMessage(event.target.value)} placeholder="Begründung für den Antrag" maxLength={4000} /><button type="submit">Skill beantragen</button></form><div className="tag-list">{mySkills.map(skill => <span className={skill.verified ? "tag verified" : "tag"} key={skill.skill_id}>{skill.name} · {skill.level}/5{skill.verified ? " ✓" : ""}</span>)}{mySkills.length === 0 && <small className="muted">Noch keine Skills hinterlegt.</small>}</div></article><article className="developer-center-card"><h3>Meine Aufgaben</h3><form className="center-form" onSubmit={createTask}><input value={taskTitle} onChange={event => setTaskTitle(event.target.value)} placeholder="Aufgabentitel" minLength={3} required /><textarea value={taskDescription} onChange={event => setTaskDescription(event.target.value)} placeholder="Beschreibung" /><select value={projectId} onChange={event => setProjectId(event.target.value)}><option value="">Ohne Projekt</option>{projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select><button type="submit">Aufgabe erstellen</button></form><div className="task-list"><select value={projectFilter} onChange={event => setProjectFilter(event.target.value)}><option value="">Alle Projekte</option>{projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select>{tasks.filter(task => !projectFilter || String(task.project?.id || "") === projectFilter).map(task => <div className="task-row" key={task.id}><div><strong>{task.title}</strong><small>{task.project ? task.project.name + " · " : ""}{task.assignee ? "Zugewiesen an " + task.assignee.username : "Nicht zugewiesen"} · Priorität {task.priority}</small></div><select value={task.status} onChange={event => void setTaskStatus(task.id, event.target.value)}><option>BACKLOG</option><option>TODO</option><option>IN_PROGRESS</option><option>REVIEW</option><option>DONE</option><option>BLOCKED</option></select><button className="small" onClick={() => void openTask(task.id)}>Öffnen</button> <button className="small danger" onClick={() => void deleteTask(task.id)}>Löschen</button></div>)}{tasks.length === 0 && <small className="muted">Noch keine Aufgaben.</small>}</div></article></div>{selectedTask && <article className="developer-center-card task-detail-card"><div className="section-head"><div><p className="eyebrow">AUFGABE #{selectedTask.id}</p><h3>{selectedTask.title}</h3></div><button className="small" type="button" onClick={() => setSelectedTask(null)}>Schließen</button></div><p className="muted">{selectedTask.description || "Keine Beschreibung."}</p><div className="review-actions">{selectedTask.status !== "DONE" && <button className="small approve" type="button" onClick={() => void submitReview()}>Zur Prüfung einreichen</button>}{isReviewer && selectedTask.approvals.filter(approval => approval.status === "PENDING").map(approval => <span className="review-pending" key={approval.id}>Prüfung offen <button className="small approve" type="button" onClick={() => void decideApproval(approval.id, "approve")}>Freigeben</button> <button className="small danger" type="button" onClick={() => void decideApproval(approval.id, "reject")}>Ablehnen</button></span>)}</div><form className="center-form" onSubmit={addTaskComment}><textarea value={taskComment} onChange={event => setTaskComment(event.target.value)} placeholder="Kommentar hinzufügen …" maxLength={10000} required /><button type="submit">Kommentar senden</button></form>{isReviewer && <div className="assignment-box"><h4>Zuweisung</h4><div className="assignment-row"><select value={selectedAssignee} onChange={event => setSelectedAssignee(event.target.value)}><option value="">Nicht zugewiesen</option>{suggestions.map(suggestion => <option key={suggestion.user_id} value={suggestion.user_id} disabled={!suggestion.eligible}>{suggestion.username} · Score {suggestion.score}{suggestion.eligible ? "" : " · nicht verfügbar"}</option>)}</select><button className="small approve" type="button" disabled={!selectedAssignee} onClick={() => void assignSelectedTask()}>Zuweisen</button></div>{suggestions.length > 0 && <small className="muted">Vorschläge berücksichtigen Projektrolle, Verfügbarkeit, bestätigte Skills und offene Aufgaben.</small>}</div>}<div className="task-detail-columns"><div><h4>Kommentare</h4>{selectedTask.comments.map(comment => <div className="task-history-item" key={comment.id}><strong>{comment.author || "Nutzer"}</strong><span>{comment.body}</span><small>{new Date(comment.created_at).toLocaleString()}</small></div>)}{selectedTask.comments.length === 0 && <small className="muted">Noch keine Kommentare.</small>}</div><div><h4>Verlauf</h4>{selectedTask.history.map(item => <div className="task-history-item" key={item.id}><strong>{item.action}</strong><small>{new Date(item.created_at).toLocaleString()}</small></div>)}</div></div></article>}{isReviewer && <article className="developer-center-card reviewer-card"><h3>Skill-Anträge prüfen</h3>{requests.map(request => <div className="task-row" key={request.id}><div><strong>{request.username} · {request.skill_name}</strong><small>Level {request.requested_level} · {request.message || "Keine Begründung"}</small></div>{request.status === "PENDING" ? <span><button className="small approve" onClick={() => void decideSkill(request.id, "approve")}>Freigeben</button> <button className="small danger" onClick={() => void decideSkill(request.id, "reject")}>Ablehnen</button></span> : <span className="status active">{request.status}</span>}</div>)}{requests.length === 0 && <small className="muted">Keine Skill-Anträge vorhanden.</small>}</article>}{isOwner && <><article className="developer-center-card reviewer-card"><h3>Berechtigungen vergeben</h3><form className="center-form" onSubmit={grantPermission}><select value={grantUserId} onChange={event => setGrantUserId(event.target.value)} required><option value="">Nutzer auswählen …</option>{adminUsers.filter(item => item.id !== currentUser.id).map(item => <option key={item.id} value={item.id}>{item.username} · {item.role}</option>)}</select><select value={grantCode} onChange={event => setGrantCode(event.target.value)} required>{permissionCatalog.map(permission => <option key={permission.code} value={permission.code}>{permission.name}</option>)}</select><button type="submit">Berechtigung vergeben</button></form><div className="task-list">{grants.filter(grant => !grant.revoked_at).map(grant => <div className="task-row" key={grant.id}><div><strong>{grant.username}</strong><small>{grant.permission_code}{grant.expires_at ? " · bis " + new Date(grant.expires_at).toLocaleDateString() : ""}</small></div><button className="small danger" onClick={() => void revokePermission(grant.id)}>Widerrufen</button></div>)}{grants.filter(grant => !grant.revoked_at).length === 0 && <small className="muted">Keine individuellen Berechtigungen vergeben.</small>}</div></article><article className="developer-center-card reviewer-card"><h3>Developer-Audit</h3><div className="task-list">{auditEntries.slice(0, 20).map(entry => <div className="task-row" key={entry.id}><div><strong>{entry.action}</strong><small>{entry.target_type} {entry.target_id ? "#" + entry.target_id : ""} · {new Date(entry.created_at).toLocaleString()}</small></div></div>)}{auditEntries.length === 0 && <small className="muted">Noch keine Developer-Audit-Ereignisse.</small>}</div></article></>}</section>;
}

function FriendsViewLegacy() {
  const [friends, setFriends] = useState<{ id: number; username: string }[]>([]);
  const [requests, setRequests] = useState<{ id: number; sender: { username: string; parent_supervised?: boolean }; receiver: { username: string }; status: string }[]>([]);
  const [chatRequests, setChatRequests] = useState<{ id: number; conversation_id: number; sender: { username: string; parent_supervised?: boolean } }[]>([]);
  const [users, setUsers] = useState<{ id: number; username: string }[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  async function load() { try { const [f, r, c] = await Promise.all([api<typeof friends>("/api/v1/social/friends"), api<typeof requests>("/api/v1/social/friends/requests"), api<typeof chatRequests>("/api/v1/conversations/requests")]); setFriends(f); setRequests(r); setChatRequests(c); } catch (e) { setError(e instanceof Error ? e.message : "Freunde konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function search() { try { setUsers(await api<typeof users>("/api/v1/social/users?q=" + encodeURIComponent(query))); } catch (e) { setError(e instanceof Error ? e.message : "Suche fehlgeschlagen."); } }
  async function action(path: string) { try { const result = await api<{ monitoring_notice?: string | null }>(path, { method: "POST" }); if (result.monitoring_notice) setError(result.monitoring_notice); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Aktion fehlgeschlagen."); } }
  return <section className="friends-view"><div className="section-head"><div><p className="eyebrow">TEAM</p><h2>Freunde und Kontakte</h2></div><span className="pill">Private Kontaktdaten geschützt</span></div><div className="friend-search"><input value={query} onChange={event => setQuery(event.target.value)} placeholder="Nutzername suchen" /><button onClick={() => void search()}>Suchen</button></div>{error && <p className="error">{error}</p>}<div className="grid"><article><h3>Suchergebnisse</h3>{users.map(item => <p key={item.id} className="row"><span>{item.username}</span><button className="small" onClick={() => void action("/api/v1/social/friends/requests/" + item.id)}>Freund hinzufügen</button></p>)}</article><article><h3>Freunde</h3>{friends.map(item => <p key={item.id} className="row"><span>{item.username}</span><button className="small" onClick={() => void action("/api/v1/social/blocks/" + item.id)}>Blockieren</button></p>)}{friends.length === 0 && <p className="muted">Noch keine Freunde.</p>}</article></div><article className="admin"><h3>Offene Anfragen</h3>{requests.filter(item => item.status === "PENDING").map(item => <p key={item.id} className="row"><span>{item.sender.username} möchte dich hinzufügen.</span><span><button className="small approve" onClick={() => void action("/api/v1/social/friends/requests/" + item.id + "/accept")}>Annehmen</button> <button className="small" onClick={() => void action("/api/v1/social/friends/requests/" + item.id + "/reject")}>Ablehnen</button></span></p>)}</article></section>;
}

function FriendsView() {
  const [friends, setFriends] = useState<{ id: number; username: string }[]>([]);
  const [requests, setRequests] = useState<{ id: number; sender: { username: string; parent_supervised?: boolean }; receiver: { username: string }; status: string }[]>([]);
  const [chatRequests, setChatRequests] = useState<{ id: number; conversation_id: number; sender: { username: string; parent_supervised?: boolean } }[]>([]);
  const [users, setUsers] = useState<{ id: number; username: string }[]>([]);
  const [query, setQuery] = useState("");
  const [activeTab, setActiveTab] = useState<"friends" | "search" | "requests" | "chat-requests">("friends");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function load() { try { const [f, r, c] = await Promise.all([api<typeof friends>("/api/v1/social/friends"), api<typeof requests>("/api/v1/social/friends/requests"), api<typeof chatRequests>("/api/v1/conversations/requests")]); setFriends(f); setRequests(r); setChatRequests(c); if (r.some(item => item.status === "PENDING" && item.sender.parent_supervised) || c.some(item => item.sender.parent_supervised)) setNotice("Hinweis: Mindestens eine Anfrage stammt von einem elterlich betreuten Konto. Die Kommunikationsinhalte können von einem verifizierten Elternteil gelesen werden."); } catch (e) { setError(e instanceof Error ? e.message : "Freunde konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function search() { if (!query.trim()) { setUsers([]); setActiveTab("search"); return; } try { setUsers(await api<typeof users>("/api/v1/social/users?q=" + encodeURIComponent(query.trim()))); setActiveTab("search"); } catch (e) { setError(e instanceof Error ? e.message : "Suche fehlgeschlagen."); } }
  async function action(path: string) { try { const result = await api<{ monitoring_notice?: string | null }>(path, { method: "POST" }); if (result.monitoring_notice) setNotice(result.monitoring_notice); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Aktion fehlgeschlagen."); } }
  async function messageFriend(id: number) { try { const conversation = await api<{ id: number; monitoring_notice?: string | null }>("/api/v1/conversations/private/" + id, { method: "POST" }); setError(""); if (conversation.monitoring_notice) setNotice(conversation.monitoring_notice); window.dispatchEvent(new CustomEvent("crafthub:open-messenger", { detail: conversation.id })); } catch (e) { setError(e instanceof Error ? e.message : "Chat konnte nicht geöffnet werden."); } }
  const pendingRequests = requests.filter(item => item.status === "PENDING");
  const tabs = [{ id: "friends" as const, label: "Meine Freunde", count: friends.length }, { id: "search" as const, label: "Personen finden", count: users.length }, { id: "requests" as const, label: "Freundschaftsanfragen", count: pendingRequests.length }, { id: "chat-requests" as const, label: "Chat-Anfragen", count: chatRequests.length }];
  return <section className="friends-view">
    <div className="section-head"><div><p className="eyebrow">COMMUNITY · KONTAKTE</p><h2>Freunde</h2><p className="muted">Verwalte deine Kontakte, finde neue Mitglieder und entscheide selbst, wer dich anschreiben darf.</p></div><button className="friends-primary-action" type="button" onClick={() => setActiveTab("search")}>Freund hinzufügen <span aria-hidden="true">↗</span></button></div>
    <div className="friends-overview"><article className="friends-stat-card"><span className="friends-stat-icon" aria-hidden="true">◉</span><div><strong>{friends.length}</strong><small>Freunde</small></div></article><article className="friends-stat-card"><span className="friends-stat-icon" aria-hidden="true">＋</span><div><strong>{pendingRequests.length}</strong><small>Offene Anfragen</small></div></article><article className="friends-stat-card"><span className="friends-stat-icon" aria-hidden="true">◌</span><div><strong>{chatRequests.length}</strong><small>Chat-Anfragen</small></div></article></div>
    <div className="friends-workspace"><div className="friends-main-panel">
      <form className="friends-search-bar" onSubmit={event => { event.preventDefault(); void search(); }}><span className="friends-search-icon" aria-hidden="true">⌕</span><input value={query} onChange={event => setQuery(event.target.value)} placeholder="Nach Nutzername suchen …" aria-label="Nutzer suchen" /><button type="submit">Suchen</button></form>
      <nav className="friends-tabs" aria-label="Kontaktbereiche">{tabs.map(tab => <button type="button" key={tab.id} className={activeTab === tab.id ? "friends-tab active" : "friends-tab"} onClick={() => setActiveTab(tab.id)}>{tab.label}<span>{tab.count}</span></button>)}</nav>
      {error && <p className="error" role="alert">{error}</p>}{notice && <p className="success" role="status">{notice}</p>}
      {activeTab === "friends" && <div className="contact-list">{friends.map(item => <article className="contact-row" key={item.id}><span className="contact-avatar" aria-hidden="true">{item.username.slice(0, 1).toUpperCase()}</span><div className="contact-copy"><strong>{item.username}</strong><span className="contact-status">Freund · Direktnachricht möglich</span></div><div className="contact-actions"><button className="small approve" type="button" onClick={() => void messageFriend(item.id)}>Nachricht</button></div></article>)}{friends.length === 0 && <div className="friends-empty"><span aria-hidden="true">◉</span><h3>Noch keine Freunde</h3><p>Suche nach Mitgliedern und sende deine erste Freundschaftsanfrage.</p><button className="small approve" type="button" onClick={() => setActiveTab("search")}>Personen finden</button></div>}</div>}
      {activeTab === "search" && <div className="contact-list">{users.map(item => <article className="contact-row" key={item.id}><span className="contact-avatar" aria-hidden="true">{item.username.slice(0, 1).toUpperCase()}</span><div className="contact-copy"><strong>{item.username}</strong><span className="contact-status">Mitglied bei CRAFTHUB</span></div><div className="contact-actions"><button className="small approve" type="button" onClick={() => void action("/api/v1/social/friends/requests/" + item.id)}>Freund hinzufügen</button></div></article>)}{users.length === 0 && <div className="friends-empty"><span aria-hidden="true">⌕</span><h3>Finde neue Kontakte</h3><p>Suche nach einem Nutzernamen, um eine Anfrage zu senden.</p></div>}</div>}
      {activeTab === "requests" && <div className="contact-list">{pendingRequests.map(item => <article className="contact-row request-row" key={item.id}><span className="contact-avatar" aria-hidden="true">{item.sender.username.slice(0, 1).toUpperCase()}</span><div className="contact-copy"><strong>{item.sender.username}</strong><small>Möchte mit dir befreundet sein.</small><span className="contact-status">Freundschaftsanfrage</span></div><div className="contact-actions"><button className="small approve" type="button" onClick={() => void action("/api/v1/social/friends/requests/" + item.id + "/accept")}>Annehmen</button><button className="small" type="button" onClick={() => void action("/api/v1/social/friends/requests/" + item.id + "/reject")}>Ablehnen</button></div></article>)}{pendingRequests.length === 0 && <div className="friends-empty"><span aria-hidden="true">✓</span><h3>Alles erledigt</h3><p>Du hast aktuell keine offenen Freundschaftsanfragen.</p></div>}</div>}
      {activeTab === "chat-requests" && <div className="contact-list">{chatRequests.map(item => <article className="contact-row request-row" key={item.id}><span className="contact-avatar" aria-hidden="true">{item.sender.username.slice(0, 1).toUpperCase()}</span><div className="contact-copy"><strong>{item.sender.username}</strong><span className="contact-status">Möchte mit dir chatten</span></div><div className="contact-actions"><button className="small approve" type="button" onClick={() => void action("/api/v1/conversations/requests/" + item.id + "/accept")}>Chat erlauben</button><button className="small danger" type="button" onClick={() => void action("/api/v1/conversations/requests/" + item.id + "/reject")}>Ablehnen</button></div></article>)}{chatRequests.length === 0 && <div className="friends-empty"><span aria-hidden="true">◌</span><h3>Keine Chat-Anfragen</h3><p>Neue Anfragen werden hier angezeigt, bevor ein Chat geöffnet wird.</p></div>}</div>}
    </div><aside className="friends-side-panel"><div className="friends-side-heading"><span className="eyebrow">KONTAKT-ÜBERSICHT</span><span className="friends-live-dot" aria-hidden="true">●</span></div><h3>Dein Netzwerk</h3><p className="muted">Behalte deine Kontakte und offenen Entscheidungen an einem Ort im Blick.</p><div className="friends-side-list"><button type="button" className="friends-side-link" onClick={() => setActiveTab("friends")}><span><strong>Freunde</strong><small>Direkt erreichbar</small></span><b>{friends.length}</b></button><button type="button" className="friends-side-link" onClick={() => setActiveTab("requests")}><span><strong>Freundschaftsanfragen</strong><small>Auf Antwort warten</small></span><b>{pendingRequests.length}</b></button><button type="button" className="friends-side-link" onClick={() => setActiveTab("chat-requests")}><span><strong>Chat-Anfragen</strong><small>Freigabe erforderlich</small></span><b>{chatRequests.length}</b></button></div><div className="friends-tip"><span aria-hidden="true">✦</span><div><strong>Gut zu wissen</strong><p>Erst bestätigte Kontakte können direkt mit dir schreiben.</p></div></div></aside></div>
  </section>;
}

type ParentChild = { id: number; username: string; age_group: string; parental_supervision: boolean; email_verified: boolean; created_at: string };
type ParentConversation = { id: number; kind: string; title: string; participants: { id: number | null; username: string }[]; created_at: string };
type ParentMessage = { id: number; sender_username: string; body: string; created_at: string; attachment?: { id: number; name: string; size: number } | null };

function ParentPortalLegacy() {
  const [child, setChild] = useState<ParentChild | null>(null);
  const [friends, setFriends] = useState<{ id: number; username: string }[]>([]);
  const [conversations, setConversations] = useState<ParentConversation[]>([]);
  const [projects, setProjects] = useState<{ id: number; name: string; description: string; role: string; members: { id: number; username: string; project_role: string }[] }[]>([]);
  const [messages, setMessages] = useState<ParentMessage[]>([]);
  const [selectedConversation, setSelectedConversation] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function load() {
    try {
      const [childData, contactData, conversationData, projectData] = await Promise.all([
        api<ParentChild>("/api/v1/parent/child"),
        api<{ friends: { id: number; username: string }[] }>("/api/v1/parent/friends"),
        api<ParentConversation[]>("/api/v1/parent/conversations"),
        api<typeof projects>("/api/v1/parent/projects"),
      ]);
      setChild(childData); setFriends(contactData.friends); setConversations(conversationData); setProjects(projectData);
      if (selectedConversation && !conversationData.some(item => item.id === selectedConversation)) setSelectedConversation(null);
    } catch (e) { setError(e instanceof Error ? e.message : "Elternaufsicht konnte nicht geladen werden."); }
  }

  useEffect(() => { void load(); }, []);
  async function openConversation(id: number) { try { setSelectedConversation(id); setMessages(await api<ParentMessage[]>(`/api/v1/parent/conversations/${id}/messages`)); } catch (e) { setError(e instanceof Error ? e.message : "Chat konnte nicht gelesen werden."); } }
  async function block(id: number) { try { await api(`/api/v1/parent/blocks/${id}`, { method: "POST" }); setNotice("Kontakt wurde blockiert."); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Kontakt konnte nicht blockiert werden."); } }
  async function removeFriend(id: number) { try { await api(`/api/v1/parent/friends/${id}`, { method: "DELETE" }); setNotice("Freundschaft wurde beendet."); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Freundschaft konnte nicht beendet werden."); } }
  async function logout() { await api("/api/v1/parent/logout", { method: "POST" }).catch(() => undefined); window.history.replaceState({}, "", "#/login"); window.location.reload(); }

  return <main className="parent-portal"><section className="section-head"><div><p className="eyebrow">ELTERNAUFSICHT · NUR LESEN</p><h1>{child ? `Sicherheit für ${child.username}` : "Elternaufsicht"}</h1><p className="muted">Eltern können Inhalte und Kontakte prüfen, aber niemals im Namen des Kindes schreiben.</p></div><button className="small" type="button" onClick={() => void logout()}>Elternzugriff beenden</button></section>{error && <p className="error" role="alert">{error}</p>}{notice && <p className="success" role="status">{notice}</p>}<div className="admin-stats"><div className="admin-stat"><span><small>Altersgruppe</small><strong>{child?.age_group || "—"}</strong></span></div><div className="admin-stat"><span><small>Freunde</small><strong>{friends.length}</strong></span></div><div className="admin-stat"><span><small>Chats</small><strong>{conversations.length}</strong></span></div><div className="admin-stat"><span><small>Projekte</small><strong>{projects.length}</strong></span></div></div><div className="parent-grid"><section className="admin-panel-card"><h2>Freunde und Kontakte</h2>{friends.length === 0 && <p className="muted">Keine Freunde vorhanden.</p>}{friends.map(friend => <div className="member-row" key={friend.id}><div><strong>{friend.username}</strong><small>Kontakt des Kindes</small></div><span><button className="small" type="button" onClick={() => void removeFriend(friend.id)}>Entfernen</button><button className="small danger" type="button" onClick={() => void block(friend.id)}>Blockieren</button></span></div>)}</section><section className="admin-panel-card"><h2>Chats lesen</h2>{conversations.length === 0 && <p className="muted">Keine Konversationen vorhanden.</p>}{conversations.map(conversation => <button className="member-row" type="button" key={conversation.id} onClick={() => void openConversation(conversation.id)}><span><strong>{conversation.title}</strong><small>{conversation.kind === "GROUP" ? "Gruppe" : "Privater Chat"}</small></span><b>Öffnen</b></button>)}{selectedConversation && <div className="parent-messages">{messages.map(message => <article key={message.id}><strong>{message.sender_username}</strong><small>{new Date(message.created_at).toLocaleString()}</small><p>{message.body}</p>{message.attachment && <a href={(import.meta.env.VITE_API_URL || "") + "/api/v1/parent/files/" + message.attachment.id + "/download"}>📎 {message.attachment.name}</a>}</article>)}</div>}</section><section className="admin-panel-card"><h2>Projekte</h2>{projects.length === 0 && <p className="muted">Keine Projekte vorhanden.</p>}{projects.map(project => <article className="member-row" key={project.id}><div><strong>{project.name}</strong><small>{project.role} · {project.members.length} Mitglieder</small></div><button className="small" type="button" onClick={() => setNotice(`${project.name}: ${project.members.map(member => member.username).join(", ") || "keine Mitglieder"}`)}>Mitglieder anzeigen</button></article>)}</section></div></main>;
}

function ParentPortal() {
  type ContactRequest = { id: number; direction: string; sender: { id: number | null; username: string }; receiver: { id: number | null; username: string }; parent_review_status: string; created_at: string };
  type ParentContacts = { friends: { id: number; username: string }[]; requests: ContactRequest[]; chat_requests: (ContactRequest & { conversation_id: number })[] };
  type ParentProjectInvitation = { id: number; project_id: number; project_name: string; inviter: { id: number | null; username: string }; role: string; created_at: string };
  const [child, setChild] = useState<ParentChild | null>(null);
  const [contacts, setContacts] = useState<ParentContacts>({ friends: [], requests: [], chat_requests: [] });
  const [conversations, setConversations] = useState<ParentConversation[]>([]);
  const [projects, setProjects] = useState<{ id: number; name: string; description: string; role: string; members: { id: number; username: string; project_role: string }[] }[]>([]);
  const [projectInvitations, setProjectInvitations] = useState<ParentProjectInvitation[]>([]);
  const [messages, setMessages] = useState<ParentMessage[]>([]);
  const [selectedConversation, setSelectedConversation] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function load() {
    try {
      const [childData, contactData, conversationData, projectData, projectInvitationData] = await Promise.all([
        api<ParentChild>("/api/v1/parent/child"),
        api<ParentContacts>("/api/v1/parent/friends"),
        api<ParentConversation[]>("/api/v1/parent/conversations"),
        api<typeof projects>("/api/v1/parent/projects"),
        api<ParentProjectInvitation[]>("/api/v1/parent/project-invitations"),
      ]);
      setChild(childData); setContacts(contactData); setConversations(conversationData); setProjects(projectData); setProjectInvitations(projectInvitationData);
    } catch (e) { setError(e instanceof Error ? e.message : "Elternaufsicht konnte nicht geladen werden."); }
  }
  useEffect(() => { void load(); }, []);
  async function decide(path: string, message: string) { try { await api(path, { method: "POST" }); setNotice(message); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Elternentscheidung konnte nicht gespeichert werden."); } }
  async function block(id: number) { await decide(`/api/v1/parent/blocks/${id}`, "Kontakt wurde blockiert."); }
  async function removeFriend(id: number) { try { await api(`/api/v1/parent/friends/${id}`, { method: "DELETE" }); setNotice("Freundschaft wurde beendet."); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Freundschaft konnte nicht beendet werden."); } }
  async function openConversation(id: number) { try { setSelectedConversation(id); setMessages(await api<ParentMessage[]>(`/api/v1/parent/conversations/${id}/messages`)); } catch (e) { setError(e instanceof Error ? e.message : "Chat konnte nicht gelesen werden."); } }
  async function decideProjectInvitation(id: number, action: "approve" | "reject") { await decide(`/api/v1/parent/project-invitations/${id}/${action}`, action === "approve" ? "Projekteinladung freigegeben." : "Projekteinladung abgelehnt."); }
  async function logout() { await api("/api/v1/parent/logout", { method: "POST" }).catch(() => undefined); window.history.replaceState({}, "", "#/login"); window.location.reload(); }
  const projectInvitationPanel = projectInvitations.length > 0 && <div className="parent-project-invitations"><h3>Projekteinladungen zur Elternfreigabe</h3>{projectInvitations.map(invitation => <div className="member-row" key={`project-invitation-${invitation.id}`}><div><strong>{invitation.project_name}</strong><small>{invitation.inviter.username} · Rolle: {invitation.role}</small></div><span><button className="small approve" type="button" onClick={() => void decideProjectInvitation(invitation.id, "approve")}>Freigeben</button><button className="small danger" type="button" onClick={() => void decideProjectInvitation(invitation.id, "reject")}>Ablehnen</button></span></div>)}</div>;

  return <main className="parent-portal"><section className="section-head"><div><p className="eyebrow">ELTERNAUFSICHT · NUR LESEN</p><h1>{child ? `Sicherheit für ${child.username}` : "Elternaufsicht"}</h1><p className="muted">Eltern können Inhalte und Kontakte prüfen, aber niemals im Namen des Kindes schreiben.</p></div><button className="small" type="button" onClick={() => void logout()}>Elternzugriff beenden</button></section>{error && <p className="error" role="alert">{error}</p>}{notice && <p className="success" role="status">{notice}</p>}<div className="admin-stats"><div className="admin-stat"><span><small>Altersgruppe</small><strong>{child?.age_group || "—"}</strong></span></div><div className="admin-stat"><span><small>Freunde</small><strong>{contacts.friends.length}</strong></span></div><div className="admin-stat"><span><small>Chats</small><strong>{conversations.length}</strong></span></div><div className="admin-stat"><span><small>Projekte</small><strong>{projects.length}</strong></span></div></div><div className="parent-grid"><section className="admin-panel-card"><h2>Kontaktanfragen</h2>{contacts.requests.map(item => <div className="member-row" key={`friend-${item.id}`}><div><strong>{item.direction === "incoming" ? item.sender.username : item.receiver.username}</strong><small>Freundschaft · Elternfreigabe: {item.parent_review_status}</small></div><span>{item.parent_review_status === "PENDING" && <><button className="small approve" type="button" onClick={() => void decide(`/api/v1/parent/friend-requests/${item.id}/approve`, "Freundschaftsanfrage freigegeben.")}>Freigeben</button><button className="small danger" type="button" onClick={() => void decide(`/api/v1/parent/friend-requests/${item.id}/reject`, "Freundschaftsanfrage abgelehnt.")}>Ablehnen</button></>}</span></div>)}{contacts.chat_requests.map(item => <div className="member-row" key={`chat-${item.id}`}><div><strong>{item.direction === "incoming" ? item.sender.username : item.receiver.username}</strong><small>Chat-Anfrage · Elternfreigabe: {item.parent_review_status}</small></div><span>{item.parent_review_status === "PENDING" && <><button className="small approve" type="button" onClick={() => void decide(`/api/v1/parent/chat-requests/${item.id}/approve`, "Chat-Anfrage freigegeben.")}>Freigeben</button><button className="small danger" type="button" onClick={() => void decide(`/api/v1/parent/chat-requests/${item.id}/reject`, "Chat-Anfrage abgelehnt.")}>Ablehnen</button></>}</span></div>)}{contacts.requests.length === 0 && contacts.chat_requests.length === 0 && <p className="muted">Keine offenen Kontaktanfragen.</p>}</section><section className="admin-panel-card"><h2>Freunde</h2>{contacts.friends.length === 0 && <p className="muted">Keine Freunde vorhanden.</p>}{contacts.friends.map(friend => <div className="member-row" key={friend.id}><div><strong>{friend.username}</strong><small>Kontakt des Kindes</small></div><span><button className="small" type="button" onClick={() => void removeFriend(friend.id)}>Entfernen</button><button className="small danger" type="button" onClick={() => void block(friend.id)}>Blockieren</button></span></div>)}</section><section className="admin-panel-card"><h2>Chats lesen</h2>{conversations.map(conversation => <button className="member-row" type="button" key={conversation.id} onClick={() => void openConversation(conversation.id)}><span><strong>{conversation.title}</strong><small>{conversation.kind === "GROUP" ? "Gruppe" : "Privater Chat"}</small></span><b>Öffnen</b></button>)}{selectedConversation && <div className="parent-messages">{messages.map(message => <article key={message.id}><strong>{message.sender_username}</strong><small>{new Date(message.created_at).toLocaleString()}</small><p>{message.body}</p>{message.attachment && <a href={(import.meta.env.VITE_API_URL || "") + "/api/v1/parent/files/" + message.attachment.id + "/download"}>📎 {message.attachment.name}</a>}</article>)}</div>}{conversations.length === 0 && <p className="muted">Keine Konversationen vorhanden.</p>}</section><section className="admin-panel-card"><h2>Projekte</h2>{projectInvitationPanel}{projects.map(project => <article className="member-row" key={project.id}><div><strong>{project.name}</strong><small>{project.role} · {project.members.length} Mitglieder</small></div><button className="small" type="button" onClick={() => setNotice(`${project.name}: ${project.members.map(member => member.username).join(", ") || "keine Mitglieder"}`)}>Mitglieder anzeigen</button></article>)}{projects.length === 0 && <p className="muted">Keine Projekte vorhanden.</p>}</section></div></main>;
}

function ParentGate({ mode, token, email, initialError, onReady }: { mode: "setup" | "login"; token: string | null; email: string; initialError?: string; onReady: () => void }) {
  const [error, setError] = useState(initialError || "");
  const [message, setMessage] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(""); setMessage("");
    const values = Object.fromEntries(new FormData(event.currentTarget).entries());
    try {
      if (mode === "setup") {
        if (!token) throw new Error("Der Einrichtungslink fehlt oder ist ungültig.");
        await api("/api/v1/parent/setup-password", { method: "POST", body: JSON.stringify({ token, password: values.password, password_confirmation: values.password_confirmation }) });
      } else {
        await api("/api/v1/parent/login", { method: "POST", body: JSON.stringify({ email: values.email, password: values.password }) });
      }
      onReady();
    } catch (e) { setError(e instanceof Error ? e.message : "Elternzugang konnte nicht eingerichtet werden."); }
  }
  return <main className="auth-page"><div className="auth-card"><div className="brand">CRAFT<span>HUB</span></div><p className="eyebrow">ELTERNKONTO · GESCHÜTZTER ZUGANG</p><h1>{mode === "setup" ? "Elternpasswort einrichten" : "Elternaufsicht anmelden"}</h1><p className="muted">Dieser Zugang ist vom Kinderkonto getrennt. Eltern können prüfen und schützen, aber nicht im Namen des Kindes schreiben.</p>{mode === "setup" ? <p className="success">Erste Einrichtung für {email}</p> : <p className="muted">Melde dich mit deiner Eltern-E-Mail und dem eigenen Elternpasswort an.</p>}<form onSubmit={submit}>{mode === "login" && <label>Eltern-E-Mail<input name="email" type="email" defaultValue={email} required /></label>}<label>{mode === "setup" ? "Neues Elternpasswort" : "Elternpasswort"}<input name="password" type="password" minLength={mode === "setup" ? 12 : 1} placeholder={mode === "setup" ? "Mindestens 12 Zeichen" : "Dein Elternpasswort"} required /></label>{mode === "setup" && <label>Passwort wiederholen<input name="password_confirmation" type="password" minLength={12} placeholder="Elternpasswort wiederholen" required /></label>}<button className="primary-action" type="submit">{mode === "setup" ? "Elternpasswort speichern" : "Sicher anmelden"}</button></form>{error && <p className="error" role="alert">{error}</p>}{message && <p className="success" role="status">{message}</p>}</div></main>;
}

type View = "dashboard" | "messenger" | "friends" | "files" | "projects" | "developer" | "admin" | "security";

const viewTitles: Record<View, string> = {
  dashboard: "Startseite",
  messenger: "Nachrichten",
  friends: "Freunde",
  files: "Dateien",
  projects: "Projekte",
  developer: "Entwicklerbereich",
  admin: "Administration",
  security: "Sicherheit & Sitzungen",
};

function viewFromLocation(): View {
  const value = window.location.hash.replace(/^#\/?/, "") as View;
  return value in viewTitles ? value : "dashboard";
}

function parentViewFromLocation(): boolean {
  return window.location.hash.replace(/^#\/?/, "").split("?")[0] === "parent";
}

function DashboardHome({ user, summary, onNavigate }: { user: User; summary: Summary | null; onNavigate: (view: View) => void }) {
  const canAdmin = summary?.permissions.admin_panel || user.role === "OWNER" || user.role === "ADMIN";
  const canDevelop = ["OWNER", "ADMIN", "DEVELOPER"].includes(user.role);
  return <section className="dashboard-home">
    <header className="page-header">
      <div><p className="eyebrow">PERSÖNLICHER ARBEITSBEREICH · {user.role}</p><h1>Hallo, {user.username}.</h1><p className="muted">Alles Wichtige für deine Community, Projekte und Entwicklung auf einen Blick.</p></div>
      <button className="primary-action" type="button" onClick={() => onNavigate("projects")}>Projekt öffnen <span aria-hidden="true">↗</span></button>
    </header>
    <article className="welcome-panel"><div><span className="label">DEIN NÄCHSTER SCHRITT</span><h2>Baue etwas, das in Erinnerung bleibt.</h2><p>Starte ein Projekt, tausche dich mit deinem Team aus oder prüfe deine offenen Aufgaben.</p></div><div className="welcome-meta"><span className="status active">Konto aktiv</span><small>{summary?.counts.users ?? "—"} Mitglieder im Netzwerk</small></div></article>
    <div className="dashboard-section-head"><div><p className="eyebrow">SCHNELLZUGRIFF</p><h2>Was möchtest du tun?</h2></div><span className="muted">Die wichtigsten Bereiche direkt erreichbar</span></div>
    <div className="quick-grid">
      <button type="button" className="quick-card" onClick={() => onNavigate("messenger")}><span className="quick-icon" aria-hidden="true">◌</span><span><strong>Nachricht schreiben</strong><small>Mit deinem Team verbunden bleiben</small></span><span className="quick-arrow" aria-hidden="true">→</span></button>
      <button type="button" className="quick-card" onClick={() => onNavigate("friends")}><span className="quick-icon" aria-hidden="true">◉</span><span><strong>Freunde verwalten</strong><small>Kontakte finden und Anfragen prüfen</small></span><span className="quick-arrow" aria-hidden="true">→</span></button>
      <button type="button" className="quick-card" onClick={() => onNavigate("files")}><span className="quick-icon" aria-hidden="true">□</span><span><strong>Datei hochladen</strong><small>Deine Projektdateien organisieren</small></span><span className="quick-arrow" aria-hidden="true">→</span></button>
      {canDevelop && <button type="button" className="quick-card" onClick={() => onNavigate("developer")}><span className="quick-icon" aria-hidden="true">&lt;/&gt;</span><span><strong>Entwicklerbereich</strong><small>Aufgaben und Skills bearbeiten</small></span><span className="quick-arrow" aria-hidden="true">→</span></button>}
    </div>
    <div className="dashboard-lower-grid"><article className="summary-card"><div className="card-heading"><div><p className="eyebrow">TEAM</p><h3>Dein Netzwerk</h3></div><button className="small" type="button" onClick={() => onNavigate("friends")}>Öffnen</button></div><strong className="summary-number">{summary?.counts.users ?? "—"}</strong><p className="muted">freigeschaltete Mitglieder</p></article><article className="summary-card"><div className="card-heading"><div><p className="eyebrow">ZUGANG</p><h3>Deine Rolle</h3></div>{canAdmin && <button className="small" type="button" onClick={() => onNavigate("admin")}>Verwalten</button>}</div><strong className="summary-role">{canAdmin ? "Administration" : user.role === "DEVELOPER" ? "Entwicklung" : "Community"}</strong><p className="muted">{canAdmin ? "Verwaltungsfunktionen sind getrennt erreichbar." : "Deine Berechtigungen bestimmen die verfügbaren Bereiche."}</p></article></div>
  </section>;
}

function App() {
  const [user, setUser] = useState<User | null>(null);
  const [parentMode, setParentMode] = useState(parentViewFromLocation);
  const [parentGate, setParentGate] = useState<"loading" | "setup" | "login" | "ready">(parentMode ? "loading" : "ready");
  const [parentToken, setParentToken] = useState<string | null>(null);
  const [parentEmail, setParentEmail] = useState("");
  const [parentError, setParentError] = useState("");
  const [view, setView] = useState<View>(() => viewFromLocation());
  const [requestedConversation, setRequestedConversation] = useState<number | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const navigate = (nextView: View) => { if (window.location.hash !== `#/${nextView}`) window.history.pushState({}, "", `#/${nextView}`); setView(nextView); setSidebarOpen(false); };
  useEffect(() => {
    const syncParentMode = () => {
      const nextParentMode = parentViewFromLocation();
      setParentMode(nextParentMode);
      if (nextParentMode) {
        setParentGate("loading");
        setParentToken(null);
        setParentEmail("");
        setParentError("");
      }
    };
    window.addEventListener("hashchange", syncParentMode);
    window.addEventListener("popstate", syncParentMode);
    return () => {
      window.removeEventListener("hashchange", syncParentMode);
      window.removeEventListener("popstate", syncParentMode);
    };
  }, []);
  useEffect(() => {
    if (parentMode) {
      const query = window.location.hash.split("?")[1] || "";
      const token = new URLSearchParams(query).get("token");
      if (token) void api<{ status: string; email?: string; token?: string }>(`/api/v1/parent/access?token=${encodeURIComponent(token)}`).then(result => { setParentEmail(result.email || ""); if (result.status === "password_setup_required") { setParentToken(result.token || token); setParentGate("setup"); } else { setParentGate("login"); } window.history.replaceState({}, "", "#/parent"); }).catch(error => { setParentError(error instanceof Error ? error.message : "Elternlink konnte nicht geprüft werden."); setParentGate("login"); });
      else void api("/api/v1/parent/child").then(() => setParentGate("ready")).catch(() => setParentGate("login"));
      return;
    }
    void api<User>("/api/v1/auth/me").then(setUser).catch(() => undefined);
  }, [parentMode]);
  useEffect(() => { if (user) void api<Summary>("/api/v1/dashboard/summary").then(setSummary).catch(() => undefined); }, [user]);
  useEffect(() => { const syncView = () => setView(viewFromLocation()); window.addEventListener("popstate", syncView); window.addEventListener("hashchange", syncView); return () => { window.removeEventListener("popstate", syncView); window.removeEventListener("hashchange", syncView); }; }, []);
  useEffect(() => { const openMessenger = (event: Event) => { setRequestedConversation((event as CustomEvent<number>).detail || null); navigate("messenger"); }; window.addEventListener("crafthub:open-messenger", openMessenger); return () => window.removeEventListener("crafthub:open-messenger", openMessenger); }, []);
  const openParentLogin = () => {
    window.history.pushState({}, "", "#/parent");
    setParentMode(true);
    setParentGate("loading");
    setParentToken(null);
    setParentEmail("");
    setParentError("");
  };
  if (parentMode) return parentGate === "ready" ? <ParentPortal /> : parentGate === "loading" ? <main className="auth-page"><div className="auth-card"><p className="muted">Elternzugang wird geprüft …</p></div></main> : <ParentGate mode={parentGate} token={parentToken} email={parentEmail} initialError={parentError} onReady={() => setParentGate("ready")} />;
  if (!user) return <Auth onLogin={setUser} onParentLogin={openParentLogin} />;

  const canAdmin = summary?.permissions.admin_panel || user.role === "OWNER" || user.role === "ADMIN";
  const canDevelop = ["OWNER", "ADMIN", "DEVELOPER"].includes(user.role);
  const navButton = (nextView: View, icon: string, label: string) => <button type="button" className={view === nextView ? "nav-button active" : "nav-button"} aria-current={view === nextView ? "page" : undefined} onClick={() => navigate(nextView)}><span className="nav-icon" aria-hidden="true">{icon}</span><span>{label}</span></button>;
  const safeView: View = (view === "admin" && !canAdmin) || (view === "developer" && !canDevelop) ? "dashboard" : view;

  return <main className="shell"><aside className={sidebarOpen ? "sidebar open" : "sidebar"}><div className="brand">CRAFT<span>HUB</span></div><div className="profile"><span className="profile-avatar" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</span><div><strong>{user.username}</strong><span>{user.role}</span></div></div><nav aria-label="Hauptnavigation"><div className="nav-group"><span className="nav-group-title">Arbeitsbereich</span>{navButton("dashboard", "⌂", "Startseite")}{navButton("messenger", "◌", "Nachrichten")}{navButton("friends", "◉", "Freunde")}{navButton("projects", "□", "Projekte")}{navButton("files", "▤", "Dateien")}</div>{canDevelop && <div className="nav-group"><span className="nav-group-title">Entwicklung</span>{navButton("developer", "</>", "Entwicklerbereich")}</div>}{canAdmin && <div className="nav-group"><span className="nav-group-title">Verwaltung</span>{navButton("admin", "▦", "Administration")}</div>}<div className="nav-group nav-group-bottom"><span className="nav-group-title">Konto</span>{navButton("security", "◈", "Sicherheit & Sitzungen")}</div></nav><button className="link logout" type="button" onClick={() => void api("/api/v1/auth/logout", { method: "POST" }).then(() => { window.history.replaceState({}, "", "#/dashboard"); setUser(null); })}><span aria-hidden="true">↪</span> Abmelden</button></aside><section className="app-stage"><header className="topbar"><div className="topbar-left"><button className="menu-toggle" type="button" aria-label="Navigation öffnen" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(value => !value)}>☰</button><div className="topbar-context"><span className="topbar-kicker">CRAFTHUB</span><span className="topbar-divider">/</span><strong>{viewTitles[safeView]}</strong></div></div><div className="topbar-actions"><NotificationCenter /><span className="topbar-user"><span className="profile-avatar" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</span><span className="topbar-user-info"><strong>{user.username}</strong><small>{user.role}</small></span></span><button className="topbar-logout" type="button" aria-label="Abmelden" onClick={() => void api("/api/v1/auth/logout", { method: "POST" }).then(() => { window.history.replaceState({}, "", "#/dashboard"); setUser(null); })}>↪</button></div></header><div className="content">{safeView === "messenger" ? <Messenger currentUser={user} initialConversationId={requestedConversation} /> : safeView === "friends" ? <FriendsView /> : safeView === "files" ? <FilesView /> : safeView === "projects" ? <ProjectsView /> : safeView === "developer" ? <DeveloperView currentUser={user} /> : safeView === "admin" ? <AdminPanel /> : safeView === "security" ? <SessionManager /> : <DashboardHome user={user} summary={summary} onNavigate={navigate} />}</div></section></main>;
}
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
