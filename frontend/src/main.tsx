import { FormEvent, StrictMode, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";
import "./messenger.css";
import "./messenger-overrides.css";
import "./messenger-flow.css";

type User = { id: number; username: string; email: string; role: string; is_active?: boolean };
type Summary = { user: User; permissions: { admin_panel: boolean }; counts: { users: number; audit_events: number } };
type AdminUser = User & { email_verified: boolean; created_at: string };
type Registration = { id: number; username: string; email: string; status: string; email_verified: boolean; expires_at: string; created_at: string };

async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch((import.meta.env.VITE_API_URL || "") + path, { ...options, credentials: "include", headers: { "Content-Type": "application/json", ...(options.headers || {}) } });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "Die Anfrage ist fehlgeschlagen.");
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

function Auth({ onLogin }: { onLogin: (user: User) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [verificationUrl, setVerificationUrl] = useState<string | null>(null);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(""); setMessage(""); setVerificationUrl(null);
    const values = Object.fromEntries(new FormData(event.currentTarget).entries());
    try {
      if (mode === "login") {
        const result = await api<{ user: User }>("/api/v1/auth/login", { method: "POST", body: JSON.stringify(values) });
        onLogin(result.user);
      } else {
        const result = await api<{ message: string; verification_url?: string }>("/api/v1/auth/register", { method: "POST", body: JSON.stringify({ ...values, accept_terms: values.accept_terms === "on" }) });
        setMessage(result.message); setVerificationUrl(result.verification_url || null);
      }
    } catch (e) { setError(e instanceof Error ? e.message : "Unbekannter Fehler"); }
  }
  return <main className="auth-page"><div className="auth-card"><div className="brand">CRAFT<span>HUB</span></div><p className="eyebrow">PRIVATE DEVELOPER NETWORK</p><h1>{mode === "login" ? "Willkommen zurück." : "Teamzugang anfragen."}</h1><p className="muted">{mode === "login" ? "Melde dich sicher an." : "Deine Anfrage wird innerhalb von 24 Stunden geprüft."}</p><form onSubmit={submit}>{mode === "register" && <input name="username" placeholder="Benutzername" minLength={3} required />}<input name="email" type="email" placeholder="E-Mail" required /><input name="password" type="password" placeholder="Passwort (mind. 12 Zeichen)" minLength={12} required />{mode === "register" && <><input name="password_confirmation" type="password" placeholder="Passwort wiederholen" minLength={12} required /><label className="check"><input name="accept_terms" type="checkbox" required /> Datenschutz und Bedingungen akzeptieren</label></>}<button type="submit">{mode === "login" ? "Anmelden" : "Registrierung senden"}</button></form>{error && <p className="error">{error}</p>}{message && <p className="success">{message}</p>}{verificationUrl && <p className="demo-link"><a href={verificationUrl}>E-Mail-Verifizierung für lokale Demo öffnen</a></p>}<button className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>{mode === "login" ? "Noch keinen Zugang? Registrieren" : "Bereits registriert? Anmelden"}</button></div></main>;
}

function AdminPanel() {
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [registrations, setRegistrations] = useState<Registration[]>([]);
  const [overview, setOverview] = useState<Record<string, number>>({});
  const [error, setError] = useState("");
  async function load() { try { const [list, stats, requests] = await Promise.all([api<AdminUser[]>("/api/v1/admin/users"), api<Record<string, number>>("/api/v1/admin/overview"), api<Registration[]>("/api/v1/admin/registrations")]); setUsers(list); setOverview(stats); setRegistrations(requests); } catch (e) { setError(e instanceof Error ? e.message : "Admin-Daten konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function updateRole(id: number, role: string) { try { await api("/api/v1/admin/users/" + id + "/role", { method: "PATCH", body: JSON.stringify({ role }) }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Rolle konnte nicht geändert werden."); } }
  async function updateStatus(user: AdminUser) { try { await api("/api/v1/admin/users/" + user.id + "/status", { method: "PATCH", body: JSON.stringify({ is_active: !user.is_active }) }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Status konnte nicht geändert werden."); } }
  async function deleteUser(user: AdminUser) { if (!window.confirm("Diesen Benutzer endgültig aus der Datenbank löschen? Der Account und seine zugehörigen Daten werden dauerhaft entfernt.")) return; try { await api("/api/v1/admin/users/" + user.id, { method: "DELETE" }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Benutzer konnte nicht endgültig gelöscht werden."); } }
  async function decide(id: number, action: "approve" | "reject") { try { const suffix = action === "reject" ? "?reason=" + encodeURIComponent("Durch Admin abgelehnt") : ""; await api("/api/v1/admin/registrations/" + id + "/" + action + suffix, { method: "POST" }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Registrierungsanfrage konnte nicht bearbeitet werden."); } }
  return <section className="admin"><div className="section-head"><div><p className="eyebrow">ADMINISTRATION</p><h2>Teamverwaltung</h2></div><span className="pill">Geschützt</span></div><div className="stats">{[["Nutzer", overview.users], ["Aktiv", overview.active_users], ["Offene Anfragen", overview.pending_registrations], ["Audit-Ereignisse", overview.audit_events]].map(([label, value]) => <div className="stat" key={String(label)}><span>{label}</span><strong>{value ?? "—"}</strong></div>)}</div>{error && <p className="error">{error}</p>}<h3>Neue Registrierungsanfragen</h3><div className="table-wrap"><table><thead><tr><th>Nutzer</th><th>E-Mail</th><th>E-Mail bestätigt</th><th>Gültig bis</th><th>Aktion</th></tr></thead><tbody>{registrations.filter(item => item.status === "PENDING").map(item => <tr key={item.id}><td>{item.username}</td><td>{item.email}</td><td><span className={item.email_verified ? "status active" : "status"}>{item.email_verified ? "Ja" : "Nein"}</span></td><td>{new Date(item.expires_at).toLocaleString()}</td><td><button className="small approve" disabled={!item.email_verified} onClick={() => void decide(item.id, "approve")}>Freigeben</button> <button className="small" onClick={() => void decide(item.id, "reject")}>Ablehnen</button></td></tr>)}{registrations.filter(item => item.status === "PENDING").length === 0 && <tr><td colSpan={5}>Keine offenen Anfragen.</td></tr>}</tbody></table></div><h3>Benutzer</h3><div className="table-wrap"><table><thead><tr><th>Nutzer</th><th>E-Mail</th><th>Rolle</th><th>Status</th><th>Aktion</th></tr></thead><tbody>{users.map(user => <tr key={user.id}><td>{user.username}</td><td>{user.email}</td><td><select value={user.role} onChange={event => void updateRole(user.id, event.target.value)}><option>OWNER</option><option>ADMIN</option><option>DEVELOPER</option><option>MEMBER</option><option>GUEST</option></select></td><td><span className={user.is_active ? "status active" : "status"}>{user.is_active ? "Aktiv" : "Gesperrt"}</span></td><td><button className="small" onClick={() => void updateStatus(user)}>{user.is_active ? "Sperren" : "Aktivieren"}</button> <button className="small danger" onClick={() => void deleteUser(user)}>Löschen</button></td></tr>)}</tbody></table></div><SecurityCenter /></section>;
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
  type ChatMessage = { id: number; sender_id: number; sender_username: string; body: string; created_at: string; edited_at?: string | null; reactions?: Reaction[]; pinned?: boolean };
  type ConversationItem = { id: number; kind: string; title?: string; created_at?: string };
  type ChatRequest = { id: number; conversation_id: number; sender: User; created_at: string };
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [userSearch, setUserSearch] = useState("");
  const [conversationSearch, setConversationSearch] = useState("");
  const [searchResults, setSearchResults] = useState<User[]>([]);
  const [friends, setFriends] = useState<User[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [typing, setTyping] = useState(false);
  const [hasOlder, setHasOlder] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const skipAutoScroll = useRef(false);
  async function loadConversations(selectFirst = true) { const items = await api<ConversationItem[]>("/api/v1/conversations"); setConversations(items); const requested = initialConversationId && items.some(item => item.id === initialConversationId) ? initialConversationId : items[0]?.id; if (selectFirst && requested) setSelected(requested); }
  async function loadMessages(conversationId: number, beforeId?: number) { const query = beforeId ? "?before_id=" + beforeId + "&limit=50" : "?limit=50"; const items = await api<ChatMessage[]>("/api/v1/conversations/" + conversationId + "/messages" + query); if (beforeId) { setMessages(current => [...items, ...current]); setHasOlder(items.length === 50); } else { setMessages(items); setHasOlder(items.length === 50); } }
  useEffect(() => { void Promise.all([loadConversations(), api<User[]>("/api/v1/social/friends")]).then(([, friendList]) => setFriends(friendList)).catch(e => setError(e instanceof Error ? e.message : "Messenger-Daten konnten nicht geladen werden.")); }, []);
  useEffect(() => { const refresh = () => { void loadConversations(false).catch(e => setError(e instanceof Error ? e.message : "Chats konnten nicht aktualisiert werden.")); void api<User[]>("/api/v1/social/friends").then(setFriends).catch(e => setError(e instanceof Error ? e.message : "Freunde konnten nicht aktualisiert werden.")); }; const timer = window.setInterval(refresh, 5000); window.addEventListener("crafthub:contacts-updated", refresh); return () => { window.clearInterval(timer); window.removeEventListener("crafthub:contacts-updated", refresh); }; }, []);
  useEffect(() => { if (!selected) { setMessages([]); setHasOlder(false); return; } void loadMessages(selected).catch(e => setError(e instanceof Error ? e.message : "Nachrichten konnten nicht geladen werden.")); const protocol = window.location.protocol === "https:" ? "wss:" : "ws:"; const socket = new WebSocket(protocol + "//" + window.location.host + "/api/v1/ws/conversations/" + selected); socket.onmessage = event => { const data = JSON.parse(event.data); if (data.type === "message") setMessages(items => items.some(item => item.id === data.message.id) ? items : [...items, data.message]); }; return () => socket.close(); }, [selected]);
  useEffect(() => { const element = document.querySelector<HTMLElement>(".messenger .messages"); if (!selected || !element) return; if (skipAutoScroll.current) { skipAutoScroll.current = false; return; } const scroll = () => { const current = document.querySelector<HTMLElement>(".messenger .messages"); if (current) current.scrollTo({ top: current.scrollHeight, behavior: "auto" }); }; const firstFrame = window.requestAnimationFrame(scroll); const timer = window.setTimeout(scroll, 120); return () => { window.cancelAnimationFrame(firstFrame); window.clearTimeout(timer); }; }, [selected, messages.length]);
  async function loadOlder() { if (!selected || !messages[0] || !hasOlder) return; skipAutoScroll.current = true; try { await loadMessages(selected, messages[0].id); } catch (e) { skipAutoScroll.current = false; setError(e instanceof Error ? e.message : "Ältere Nachrichten konnten nicht geladen werden."); } }
  async function searchUsers() { if (!userSearch.trim()) { setSearchResults([]); return; } try { const result = await api<User[]>("/api/v1/social/users?q=" + encodeURIComponent(userSearch.trim())); setSearchResults(result.filter(item => !friends.some(friend => friend.id === item.id))); } catch (e) { setError(e instanceof Error ? e.message : "Nutzer konnten nicht gesucht werden."); } }
  async function startConversation(userId: number) { try { const conversation = await api<{ id: number; status?: string }>("/api/v1/conversations/private/" + userId, { method: "POST" }); await loadConversations(false); setUserSearch(""); setSearchResults([]); if (conversation.status === "pending") setNotice("Chat-Anfrage gesendet. Der Empfänger muss sie zuerst bestätigen."); else { setSelected(conversation.id); setNotice("Konversation geöffnet."); } } catch (e) { setError(e instanceof Error ? e.message : "Chat-Anfrage konnte nicht gesendet werden."); } }
  async function send(event: FormEvent) { event.preventDefault(); if (!selected || !draft.trim()) return; try { const message = await api<ChatMessage>("/api/v1/conversations/" + selected + "/messages", { method: "POST", body: JSON.stringify({ body: draft }) }); setMessages(items => items.some(item => item.id === message.id) ? items : [...items, message]); setDraft(""); setTyping(false); } catch (e) { setError(e instanceof Error ? e.message : "Nachricht konnte nicht gesendet werden."); } }
  async function messageAction(message: ChatMessage, action: "delete" | "pin" | "unpin") { if (!selected) return; try { await api("/api/v1/conversations/" + selected + "/messages/" + message.id + (action === "pin" || action === "unpin" ? "/pin" : ""), { method: action === "delete" ? "DELETE" : action === "pin" ? "POST" : "DELETE" }); if (action === "delete") await loadMessages(selected); else setMessages(items => items.map(item => item.id === message.id ? { ...item, pinned: action === "pin" } : item)); setNotice(action === "delete" ? "Nachricht gelöscht." : action === "pin" ? "Nachricht angeheftet." : "Anheften entfernt."); } catch (e) { setError(e instanceof Error ? e.message : "Aktion konnte nicht ausgeführt werden."); } }
  async function react(message: ChatMessage, emoji: string) { if (!selected) return; try { const updated = await api<ChatMessage>("/api/v1/conversations/" + selected + "/messages/" + message.id + "/reactions", { method: "POST", body: JSON.stringify({ emoji }) }); setMessages(items => items.map(item => item.id === message.id ? updated : item)); } catch (e) { setError(e instanceof Error ? e.message : "Reaktion konnte nicht gespeichert werden."); } }
  async function saveEdit(message: ChatMessage) { if (!selected || !editDraft.trim()) return; try { const updated = await api<ChatMessage>("/api/v1/conversations/" + selected + "/messages/" + message.id, { method: "PATCH", body: JSON.stringify({ body: editDraft }) }); setMessages(items => items.map(item => item.id === message.id ? updated : item)); setEditing(null); } catch (e) { setError(e instanceof Error ? e.message : "Nachricht konnte nicht bearbeitet werden."); } }
  const visibleConversations = conversations.filter(item => (item.title || "Chat").toLowerCase().includes(conversationSearch.toLowerCase()));
  const activeConversation = conversations.find(item => item.id === selected);
  return <section className="messenger"><div className="section-head"><div><p className="eyebrow">KOMMUNIKATION</p><h2>Messenger</h2><p className="muted">Sicherer Teamchat mit Live-Nachrichten und moderierten Aktionen.</p></div><span className="pill">● Live · geschützt</span></div>{error && <p className="error">{error}</p>}{notice && <p className="success">{notice}</p>}<div className="new-chat"><strong>Neue Konversation starten</strong><div className="search-row"><input value={userSearch} onChange={event => setUserSearch(event.target.value)} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); void searchUsers(); } }} placeholder="Nutzername oder E-Mail suchen …" /><button type="button" onClick={() => void searchUsers()}>Suchen</button></div>{searchResults.map(user => <button className="search-result" type="button" key={user.id} onClick={() => void startConversation(user.id)}><span>◉ {user.username}</span><small>{user.email} · Chat starten</small></button>)}</div><div className="chat-layout"><aside className="conversation-list"><div className="conversation-heading"><strong>Chats</strong><span>{conversations.length}</span></div><input className="conversation-filter" value={conversationSearch} onChange={event => setConversationSearch(event.target.value)} placeholder="Chats filtern …" />{visibleConversations.length === 0 && <p className="muted">Keine Chats vorhanden.</p>}{visibleConversations.map(item => <button className={selected === item.id ? "conversation selected" : "conversation"} key={item.id} onClick={() => setSelected(item.id)}><span className="conversation-avatar">{(item.title || "C").slice(0, 1).toUpperCase()}</span><span>{item.title || "Chat"}<small>{item.kind === "GROUP" ? "Gruppe" : "Privater Chat"}</small></span></button>)}</aside><div className="chat-window">{selected ? <><div className="chat-header"><div><strong>{activeConversation?.title || "Chat"}</strong><small>● Aktiv · {activeConversation?.kind === "GROUP" ? "Gruppenkonversation" : "Privater Chat"}</small></div><button className="small" onClick={() => setNotice("Weitere Chat-Einstellungen folgen.")}>•••</button></div><div className="messages">{hasOlder && <button className="load-older" onClick={() => void loadOlder()}>Ältere Nachrichten laden</button>}{messages.length === 0 && <div className="empty-chat"><span>✦</span><strong>Dein Chat ist bereit</strong><p>Schreibe die erste Nachricht in dieser Konversation.</p></div>}{messages.map(message => <div className={message.pinned ? (message.sender_id === currentUser.id ? "message own pinned" : "message pinned") : (message.sender_id === currentUser.id ? "message own" : "message")} key={message.id}><div className="message-meta"><strong>{message.sender_username}</strong><small>{new Date(message.created_at).toLocaleString()}{message.edited_at ? " · bearbeitet" : ""}</small></div>{editing === message.id ? <div className="edit-box"><textarea value={editDraft} onChange={event => setEditDraft(event.target.value)} maxLength={10000} /><button className="small approve" onClick={() => void saveEdit(message)}>Speichern</button> <button className="small" onClick={() => setEditing(null)}>Abbrechen</button></div> : <><p>{message.body}</p><div className="message-actions"><button onClick={() => void react(message, "👍")}>👍</button><button onClick={() => void react(message, "❤️")}>❤️</button><button onClick={() => void react(message, "🚀")}>🚀</button>{message.sender_id === currentUser.id && <button onClick={() => { setEditing(message.id); setEditDraft(message.body); }}>Bearbeiten</button>}<button onClick={() => void messageAction(message, message.pinned ? "unpin" : "pin")}>{message.pinned ? "Lösen" : "Anheften"}</button>{(message.sender_id === currentUser.id || currentUser.role === "OWNER" || currentUser.role === "ADMIN") && <button className="danger-text" onClick={() => void messageAction(message, "delete")}>Löschen</button>}</div>{message.reactions && message.reactions.length > 0 && <div className="reactions">{message.reactions.map((reaction, index) => <span key={reaction.emoji + index}>{reaction.emoji}</span>)}</div>}</>}</div>)}</div><div className="typing-line">{typing ? "Du schreibst …" : "Sicher verbunden"}</div><form className="message-form" onSubmit={send}><textarea value={draft} onChange={event => { setDraft(event.target.value); setTyping(event.target.value.length > 0); }} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(event); } }} placeholder="Nachricht schreiben … · Enter zum Senden · Shift+Enter für neue Zeile" maxLength={10000} /><button type="submit">Senden&nbsp;↗</button></form></> : <div className="chat-placeholder"><span>✦</span><h3>Wähle einen Chat</h3><p>Starte oben eine neue Konversation oder wähle einen bestehenden Chat aus.</p></div>}</div></div></section>;
}

function FilesView() {
  const [files, setFiles] = useState<{ id: number; name: string; size: number; content_type: string; created_at: string }[]>([]);
  const [error, setError] = useState("");
  async function load() { try { setFiles(await api<typeof files>("/api/v1/files")); } catch (e) { setError(e instanceof Error ? e.message : "Dateien konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function remove(file: typeof files[number]) { if (!window.confirm("Diese Datei endgültig vom Server löschen?")) return; try { await api("/api/v1/files/" + file.id, { method: "DELETE" }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Datei konnte nicht gelöscht werden."); } }
  async function upload(event: FormEvent<HTMLFormElement>) { event.preventDefault(); const uploadForm = event.currentTarget; const input = uploadForm.elements.namedItem("file"); if (!(input instanceof HTMLInputElement) || !input.files?.[0]) return; const form = new FormData(); form.append("upload", input.files[0]); try { const response = await fetch((import.meta.env.VITE_API_URL || "") + "/api/v1/files", { method: "POST", body: form, credentials: "include" }); if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(data.detail || "Upload fehlgeschlagen."); } uploadForm.reset(); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Upload fehlgeschlagen."); } }
  return <section className="files-view"><div className="section-head"><div><p className="eyebrow">PRIVATE STORAGE</p><h2>Dateien</h2></div><span className="pill">10 GB pro Datei</span></div><form className="upload-form" onSubmit={upload}><input name="file" type="file" accept=".jar,.zip,.rar,.java,.json,.yaml,.yml,.txt,.md,.png,.jpg,.jpeg,.webp,.pdf" required /><button type="submit">Hochladen</button></form>{error && <p className="error">{error}</p>}<div className="table-wrap"><table><thead><tr><th>Datei</th><th>Größe</th><th>Hochgeladen</th><th>Aktion</th></tr></thead><tbody>{files.map(file => <tr key={file.id}><td>{file.name}</td><td>{file.size >= 1024 * 1024 ? (file.size / (1024 * 1024)).toFixed(1) + " MB" : Math.round(file.size / 1024) + " KB"}</td><td>{new Date(file.created_at).toLocaleString()}</td><td><a className="small" href={(import.meta.env.VITE_API_URL || "") + "/api/v1/files/" + file.id + "/download"}>Download</a> <button className="small danger" onClick={() => void remove(file)}>Löschen</button></td></tr>)}{files.length === 0 && <tr><td colSpan={4}>Noch keine Dateien hochgeladen.</td></tr>}</tbody></table></div></section>;
}

function ProjectsView() {
  const [projects, setProjects] = useState<{ id: number; name: string; description: string; visibility: string; role: string | null }[]>([]);
  const [invitations, setInvitations] = useState<{ id: number; project_id: number; project_name: string | null; inviter_username: string | null; role: string; status: string }[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [members, setMembers] = useState<{ user_id: number; username: string | null; email: string | null; user_role: string | null; project_role: string; is_active: boolean }[]>([]);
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
    return <section className="workspace-panel"><div className="section-head"><div><p className="eyebrow">CODE STUDIO · WORKSPACES</p><h3>Entwicklungsumgebungen</h3></div><span className={runtime?.ready ? "pill" : "pill warning"}>{runtimeLabel}</span></div><p className="muted">Workspaces werden serverseitig kontrolliert. Die browserbasierte VS-Code-IDE wird erst über das authentifizierte Gateway geöffnet.</p>{runtime && !runtime.ready && <p className="warning-text">{runtime.reason}</p>}{error && <p className="error">{error}</p>}<form className="workspace-form" onSubmit={create}><input value={name} onChange={event => setName(event.target.value)} placeholder="Workspace-Name" minLength={3} required /><select value={profile} onChange={event => setProfile(event.target.value)}><option value="FULL_STACK">Full-Stack</option><option value="PYTHON_FASTAPI">Python / FastAPI</option><option value="REACT_TYPESCRIPT">React / TypeScript</option><option value="MINECRAFT">Minecraft</option><option value="DATABASE">Datenbank</option><option value="DEVOPS">DevOps</option><option value="TESTING">Testing</option></select><button type="submit">Workspace anfordern</button></form><div className="workspace-list">{workspaces.length === 0 && <p className="muted">Noch keine Workspaces.</p>}{workspaces.map(workspace => <article className="workspace-row" key={workspace.id}><div><strong>{workspace.name}</strong><small>{workspace.profile} · {workspace.owner?.username || "Nutzer"} · {workspace.runtime_provider}</small><span className={workspace.status === "RUNNING" ? "status active" : "status"}>{workspace.status}</span>{["QUEUED", "PROVISIONING", "STARTING"].includes(workspace.status) && !runtime?.ready && <small className="warning-text">Runtime wartet: {runtime?.reason || "Noch nicht bereit."}</small>}{workspace.failure_reason && <small className="error">{workspace.failure_reason}</small>}</div><div className="workspace-actions"><button className="small" type="button" disabled={!nextStatus[workspace.status]} onClick={() => void transition(workspace)}>{workspace.status === "RUNNING" ? "Pausieren" : workspace.status === "IDLE" ? "Fortsetzen" : nextStatus[workspace.status] ? "Weiter" : "Runtime wartet"}</button><button className="small" type="button" disabled={!workspace.gateway_ready} onClick={() => void openStudio(workspace)}>Code Studio</button></div></article>)}</div></section>;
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

            <div className="section-head">
                <div>
                    <p className="eyebrow">MINECRAFT DEVELOPMENT</p>
                    <h2>Error Center</h2>
                </div>

                <span className="pill">Team-Workflow</span>
            </div>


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
                                        {bug.status}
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

            <WorkspacePanel />
            <DeveloperCenterPanel currentUser={currentUser} />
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

  return <section className="developer-center"><div className="section-head"><div><p className="eyebrow">DEVELOPER COMMAND CENTER</p><h2>Entwicklerprofil & Workflow</h2><p className="muted">Rollenbasierte Skills, Aufgaben und Freigaben mit serverseitiger Prüfung.</p></div><span className="pill">{currentUser.role}</span></div>{error && <p className="error">{error}</p>}{notice && <p className="success">{notice}</p>}<div className="developer-center-grid"><article className="developer-center-card"><h3>Mein Profil</h3><form className="center-form" onSubmit={saveProfile}><input value={profile.display_name || ""} onChange={event => setProfile({ ...profile, display_name: event.target.value })} placeholder="Anzeigename" /><input value={profile.github_username || ""} onChange={event => setProfile({ ...profile, github_username: event.target.value })} placeholder="GitHub-Benutzername" /><input value={profile.timezone || ""} onChange={event => setProfile({ ...profile, timezone: event.target.value })} placeholder="Zeitzone, z. B. Europe/Berlin" /><select value={profile.availability} onChange={event => setProfile({ ...profile, availability: event.target.value })}><option value="AVAILABLE">Verfügbar</option><option value="BUSY">Beschäftigt</option><option value="AWAY">Abwesend</option></select><textarea value={profile.bio || ""} onChange={event => setProfile({ ...profile, bio: event.target.value })} placeholder="Kurzprofil" maxLength={4000} /><button type="submit">Profil speichern</button></form></article><article className="developer-center-card"><h3>Skills</h3><form className="center-form" onSubmit={requestSkill}><select value={skillId} onChange={event => setSkillId(event.target.value)} required><option value="">Skill auswählen …</option>{skills.map(skill => <option key={skill.id} value={skill.id}>{skill.name}</option>)}</select><select value={requestedLevel} onChange={event => setRequestedLevel(event.target.value)}><option value="1">Level 1 · Basis</option><option value="2">Level 2 · Fortgeschritten</option><option value="3">Level 3 · Sicher</option><option value="4">Level 4 · Senior</option><option value="5">Level 5 · Spezialist</option></select><textarea value={requestMessage} onChange={event => setRequestMessage(event.target.value)} placeholder="Begründung für den Antrag" maxLength={4000} /><button type="submit">Skill beantragen</button></form><div className="tag-list">{mySkills.map(skill => <span className={skill.verified ? "tag verified" : "tag"} key={skill.skill_id}>{skill.name} · {skill.level}/5{skill.verified ? " ✓" : ""}</span>)}{mySkills.length === 0 && <small className="muted">Noch keine Skills hinterlegt.</small>}</div></article><article className="developer-center-card"><h3>Meine Aufgaben</h3><form className="center-form" onSubmit={createTask}><input value={taskTitle} onChange={event => setTaskTitle(event.target.value)} placeholder="Aufgabentitel" minLength={3} required /><textarea value={taskDescription} onChange={event => setTaskDescription(event.target.value)} placeholder="Beschreibung" /><select value={projectId} onChange={event => setProjectId(event.target.value)}><option value="">Ohne Projekt</option>{projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select><button type="submit">Aufgabe erstellen</button></form><div className="task-list"><select value={projectFilter} onChange={event => setProjectFilter(event.target.value)}><option value="">Alle Projekte</option>{projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select>{tasks.filter(task => !projectFilter || String(task.project?.id || "") === projectFilter).map(task => <div className="task-row" key={task.id}><div><strong>{task.title}</strong><small>{task.project ? task.project.name + " · " : ""}{task.assignee ? "Zugewiesen an " + task.assignee.username : "Nicht zugewiesen"} · Priorität {task.priority}</small></div><select value={task.status} onChange={event => void setTaskStatus(task.id, event.target.value)}><option>BACKLOG</option><option>TODO</option><option>IN_PROGRESS</option><option>REVIEW</option><option>DONE</option><option>BLOCKED</option></select><button className="small" onClick={() => void openTask(task.id)}>Öffnen</button> <button className="small danger" onClick={() => void deleteTask(task.id)}>Löschen</button></div>)}{tasks.length === 0 && <small className="muted">Noch keine Aufgaben.</small>}</div></article></div>{selectedTask && <article className="developer-center-card task-detail-card"><div className="section-head"><div><p className="eyebrow">AUFGABE #{selectedTask.id}</p><h3>{selectedTask.title}</h3></div><button className="small" type="button" onClick={() => setSelectedTask(null)}>Schließen</button></div><p className="muted">{selectedTask.description || "Keine Beschreibung."}</p><div className="review-actions">{selectedTask.status !== "DONE" && <button className="small approve" type="button" onClick={() => void submitReview()}>Zur Prüfung einreichen</button>}{isReviewer && selectedTask.approvals.filter(approval => approval.status === "PENDING").map(approval => <span className="review-pending" key={approval.id}>Prüfung offen <button className="small approve" type="button" onClick={() => void decideApproval(approval.id, "approve")}>Freigeben</button> <button className="small danger" type="button" onClick={() => void decideApproval(approval.id, "reject")}>Ablehnen</button></span>)}</div><form className="center-form" onSubmit={addTaskComment}><textarea value={taskComment} onChange={event => setTaskComment(event.target.value)} placeholder="Kommentar hinzufügen …" maxLength={10000} required /><button type="submit">Kommentar senden</button></form>{isReviewer && <div className="assignment-box"><h4>Zuweisung</h4><div className="assignment-row"><select value={selectedAssignee} onChange={event => setSelectedAssignee(event.target.value)}><option value="">Nicht zugewiesen</option>{suggestions.map(suggestion => <option key={suggestion.user_id} value={suggestion.user_id} disabled={!suggestion.eligible}>{suggestion.username} · Score {suggestion.score}{suggestion.eligible ? "" : " · nicht verfügbar"}</option>)}</select><button className="small approve" type="button" disabled={!selectedAssignee} onClick={() => void assignSelectedTask()}>Zuweisen</button></div>{suggestions.length > 0 && <small className="muted">Vorschläge berücksichtigen Projektrolle, Verfügbarkeit, bestätigte Skills und offene Aufgaben.</small>}</div>}<div className="task-detail-columns"><div><h4>Kommentare</h4>{selectedTask.comments.map(comment => <div className="task-history-item" key={comment.id}><strong>{comment.author || "Nutzer"}</strong><span>{comment.body}</span><small>{new Date(comment.created_at).toLocaleString()}</small></div>)}{selectedTask.comments.length === 0 && <small className="muted">Noch keine Kommentare.</small>}</div><div><h4>Verlauf</h4>{selectedTask.history.map(item => <div className="task-history-item" key={item.id}><strong>{item.action}</strong><small>{new Date(item.created_at).toLocaleString()}</small></div>)}</div></div></article>}{isReviewer && <article className="developer-center-card reviewer-card"><h3>Skill-Anträge prüfen</h3>{requests.map(request => <div className="task-row" key={request.id}><div><strong>{request.username} · {request.skill_name}</strong><small>Level {request.requested_level} · {request.message || "Keine Begründung"}</small></div>{request.status === "PENDING" ? <span><button className="small approve" onClick={() => void decideSkill(request.id, "approve")}>Freigeben</button> <button className="small danger" onClick={() => void decideSkill(request.id, "reject")}>Ablehnen</button></span> : <span className="status active">{request.status}</span>}</div>)}{requests.length === 0 && <small className="muted">Keine Skill-Anträge vorhanden.</small>}</article>}{isOwner && <><article className="developer-center-card reviewer-card"><h3>Berechtigungen vergeben</h3><form className="center-form" onSubmit={grantPermission}><select value={grantUserId} onChange={event => setGrantUserId(event.target.value)} required><option value="">Nutzer auswählen …</option>{adminUsers.filter(item => item.id !== currentUser.id).map(item => <option key={item.id} value={item.id}>{item.username} · {item.role}</option>)}</select><select value={grantCode} onChange={event => setGrantCode(event.target.value)} required>{permissionCatalog.map(permission => <option key={permission.code} value={permission.code}>{permission.name}</option>)}</select><button type="submit">Berechtigung vergeben</button></form><div className="task-list">{grants.filter(grant => !grant.revoked_at).map(grant => <div className="task-row" key={grant.id}><div><strong>{grant.username}</strong><small>{grant.permission_code}{grant.expires_at ? " · bis " + new Date(grant.expires_at).toLocaleDateString() : ""}</small></div><button className="small danger" onClick={() => void revokePermission(grant.id)}>Widerrufen</button></div>)}{grants.filter(grant => !grant.revoked_at).length === 0 && <small className="muted">Keine individuellen Berechtigungen vergeben.</small>}</div></article><article className="developer-center-card reviewer-card"><h3>Developer-Audit</h3><div className="task-list">{auditEntries.slice(0, 20).map(entry => <div className="task-row" key={entry.id}><div><strong>{entry.action}</strong><small>{entry.target_type} {entry.target_id ? "#" + entry.target_id : ""} · {new Date(entry.created_at).toLocaleString()}</small></div></div>)}{auditEntries.length === 0 && <small className="muted">Noch keine Developer-Audit-Ereignisse.</small>}</div></article></>}</section>;
}

function FriendsViewLegacy() {
  const [friends, setFriends] = useState<{ id: number; username: string; email: string }[]>([]);
  const [requests, setRequests] = useState<{ id: number; sender: { username: string }; receiver: { username: string }; status: string }[]>([]);
  const [chatRequests, setChatRequests] = useState<{ id: number; conversation_id: number; sender: { username: string; email: string } }[]>([]);
  const [users, setUsers] = useState<{ id: number; username: string; email: string }[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  async function load() { try { const [f, r, c] = await Promise.all([api<typeof friends>("/api/v1/social/friends"), api<typeof requests>("/api/v1/social/friends/requests"), api<typeof chatRequests>("/api/v1/conversations/requests")]); setFriends(f); setRequests(r); setChatRequests(c); } catch (e) { setError(e instanceof Error ? e.message : "Freunde konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function search() { try { setUsers(await api<typeof users>("/api/v1/social/users?q=" + encodeURIComponent(query))); } catch (e) { setError(e instanceof Error ? e.message : "Suche fehlgeschlagen."); } }
  async function action(path: string) { try { await api(path, { method: "POST" }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Aktion fehlgeschlagen."); } }
  return <section className="friends-view"><div className="section-head"><div><p className="eyebrow">TEAM</p><h2>Freunde und Kontakte</h2></div><span className="pill">Blockierungen werden respektiert</span></div><div className="friend-search"><input value={query} onChange={event => setQuery(event.target.value)} placeholder="Nutzer oder E-Mail suchen" /><button onClick={() => void search()}>Suchen</button></div>{error && <p className="error">{error}</p>}<div className="grid"><article><h3>Suchergebnisse</h3>{users.map(item => <p key={item.id} className="row"><span>{item.username}</span><button className="small" onClick={() => void action("/api/v1/social/friends/requests/" + item.id)}>Freund hinzufügen</button></p>)}</article><article><h3>Freunde</h3>{friends.map(item => <p key={item.id} className="row"><span>{item.username}</span><button className="small" onClick={() => void action("/api/v1/social/blocks/" + item.id)}>Blockieren</button></p>)}{friends.length === 0 && <p className="muted">Noch keine Freunde.</p>}</article></div><article className="admin"><h3>Offene Anfragen</h3>{requests.filter(item => item.status === "PENDING").map(item => <p key={item.id} className="row"><span>{item.sender.username} möchte dich hinzufügen.</span><span><button className="small approve" onClick={() => void action("/api/v1/social/friends/requests/" + item.id + "/accept")}>Annehmen</button> <button className="small" onClick={() => void action("/api/v1/social/friends/requests/" + item.id + "/reject")}>Ablehnen</button></span></p>)}</article></section>;
}

function FriendsView() {
  const [friends, setFriends] = useState<{ id: number; username: string; email: string }[]>([]);
  const [requests, setRequests] = useState<{ id: number; sender: { username: string }; receiver: { username: string }; status: string }[]>([]);
  const [chatRequests, setChatRequests] = useState<{ id: number; conversation_id: number; sender: { username: string; email: string } }[]>([]);
  const [users, setUsers] = useState<{ id: number; username: string; email: string }[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  async function load() { try { const [f, r, c] = await Promise.all([api<typeof friends>("/api/v1/social/friends"), api<typeof requests>("/api/v1/social/friends/requests"), api<typeof chatRequests>("/api/v1/conversations/requests")]); setFriends(f); setRequests(r); setChatRequests(c); } catch (e) { setError(e instanceof Error ? e.message : "Freunde konnten nicht geladen werden."); } }
  useEffect(() => { void load(); }, []);
  async function search() { try { setUsers(await api<typeof users>("/api/v1/social/users?q=" + encodeURIComponent(query))); } catch (e) { setError(e instanceof Error ? e.message : "Suche fehlgeschlagen."); } }
  async function action(path: string) { try { await api(path, { method: "POST" }); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Aktion fehlgeschlagen."); } }
  async function messageFriend(id: number) { try { const conversation = await api<{ id: number }>("/api/v1/conversations/private/" + id, { method: "POST" }); setError(""); window.dispatchEvent(new CustomEvent("crafthub:open-messenger", { detail: conversation.id })); } catch (e) { setError(e instanceof Error ? e.message : "Chat konnte nicht geöffnet werden."); } }
  return <section className="friends-view"><div className="section-head"><div><p className="eyebrow">TEAM</p><h2>Freunde & Chat-Anfragen</h2><p className="muted">Freunde kannst du direkt anschreiben. Neue Chats mit anderen Nutzern müssen zuerst bestätigt werden.</p></div><span className="pill">Kontakte</span></div><div className="friend-search"><input value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === "Enter") void search(); }} placeholder="Nutzer oder E-Mail suchen" /><button onClick={() => void search()}>Suchen</button></div>{error && <p className="error">{error}</p>}<div className="grid"><article><h3>Meine Freunde</h3>{friends.map(item => <p key={item.id} className="row"><span><strong>{item.username}</strong><small>{item.email}</small></span><button className="small approve" onClick={() => void messageFriend(item.id)}>Nachricht</button></p>)}{friends.length === 0 && <p className="muted">Noch keine Freunde. Suche oben nach Nutzern.</p>}</article><article><h3>Suchergebnisse</h3>{users.map(item => <p key={item.id} className="row"><span><strong>{item.username}</strong><small>{item.email}</small></span><button className="small" onClick={() => void action("/api/v1/social/friends/requests/" + item.id)}>Freund hinzufügen</button></p>)}{users.length === 0 && <p className="muted">Suche nach einem Nutzer, um eine Freundschaftsanfrage zu senden.</p>}</article></div><article className="admin"><h3>Offene Freundschaftsanfragen</h3>{requests.filter(item => item.status === "PENDING").map(item => <p key={item.id} className="row"><span>{item.sender.username} möchte dich hinzufügen.</span><span><button className="small approve" onClick={() => void action("/api/v1/social/friends/requests/" + item.id + "/accept")}>Annehmen</button> <button className="small" onClick={() => void action("/api/v1/social/friends/requests/" + item.id + "/reject")}>Ablehnen</button></span></p>)}{requests.filter(item => item.status === "PENDING").length === 0 && <p className="muted">Keine offenen Freundschaftsanfragen.</p>}</article><article className="admin chat-request-card"><h3>Neue Chat-Anfragen</h3>{chatRequests.map(item => <p key={item.id} className="row"><span><strong>{item.sender.username}</strong><small>{item.sender.email} möchte mit dir chatten.</small></span><span><button className="small approve" onClick={() => void action("/api/v1/conversations/requests/" + item.id + "/accept")}>Chat erlauben</button> <button className="small danger" onClick={() => void action("/api/v1/conversations/requests/" + item.id + "/reject")}>Ablehnen</button></span></p>)}{chatRequests.length === 0 && <p className="muted">Keine neuen Chat-Anfragen.</p>}</article></section>;
}

function App() {
  const [user, setUser] = useState<User | null>(null);
  const [view, setView] = useState<"dashboard" | "messenger" | "files" | "projects" | "developer" | "friends">("dashboard");
  const [requestedConversation, setRequestedConversation] = useState<number | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  useEffect(() => { void api<User>("/api/v1/auth/me").then(setUser).catch(() => undefined); }, []);
  useEffect(() => { if (user) void api<Summary>("/api/v1/dashboard/summary").then(setSummary).catch(() => undefined); }, [user]);
  useEffect(() => { const openMessenger = (event: Event) => { setRequestedConversation((event as CustomEvent<number>).detail || null); setView("messenger"); }; window.addEventListener("crafthub:open-messenger", openMessenger); return () => window.removeEventListener("crafthub:open-messenger", openMessenger); }, []);
  if (!user) return <Auth onLogin={setUser} />;
   return <main className="shell"><aside><div className="brand">CRAFT<span>HUB</span></div><div className="profile"><strong>{user.username}</strong><span>{user.role}</span></div><NotificationCenter /><nav><button className={view === "dashboard" ? "nav-button active" : "nav-button"} onClick={() => setView("dashboard")}>Dashboard</button><button className={view === "messenger" ? "nav-button active" : "nav-button"} onClick={() => setView("messenger")}>Messenger</button><button className={view === "friends" ? "nav-button active" : "nav-button"} onClick={() => setView("friends")}>Freunde</button><button className={view === "files" ? "nav-button active" : "nav-button"} onClick={() => setView("files")}>Dateien</button><button className={view === "projects" ? "nav-button active" : "nav-button"} onClick={() => setView("projects")}>Projekte</button><button className={view === "developer" ? "nav-button active" : "nav-button"} onClick={() => setView("developer")}>Developer Tools</button>{(user.role === "OWNER" || user.role === "ADMIN") && <a>Administration</a>}</nav><button className="link logout" onClick={() => void api("/api/v1/auth/logout", { method: "POST" }).then(() => setUser(null))}>Abmelden</button></aside><section className="content">{view === "messenger" ? <Messenger currentUser={user} initialConversationId={requestedConversation} /> : view === "friends" ? <FriendsView /> : view === "files" ? <FilesView /> : view === "projects" ? <ProjectsView /> : view === "developer" ? <DeveloperView currentUser={user} /> : <><header><p className="eyebrow">DASHBOARD · {user.role}</p><h1>Hallo, {user.username}.</h1><p className="muted">Dein privater Arbeitsbereich für Kommunikation und Minecraft-Entwicklung.</p></header><div className="grid"><article><span className="label">TEAM</span><strong>{summary?.counts.users ?? "—"} Mitglieder</strong><p>Nur freigegebene Accounts können CraftHub verwenden.</p></article><article><span className="label">BERECHTIGUNG</span><strong>{summary?.permissions.admin_panel ? "Administrationszugang" : "Teammitglied"}</strong><p>Deine Rolle steuert alle serverseitigen Zugriffe.</p></article></div><SessionManager />{summary?.permissions.admin_panel && <AdminPanel />}</>}</section></main>;
}
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
