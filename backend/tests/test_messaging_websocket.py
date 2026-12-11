from uuid import uuid4

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.messaging.models import Conversation, ConversationMember, ConversationType


def test_v2_websocket_auth_and_message_flow() -> None:
    password = "websocket-v2-password-123"
    username = "ws-v2-" + uuid4().hex[:8]
    email = f"{username}@example.com"
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = User(username=username, email=email, password_hash=hash_password(password), email_verified=True)
            peer = User(username=username + "-peer", email=f"{username}-peer@example.com", password_hash=hash_password(password), email_verified=True)
            db.add_all([user, peer])
            db.flush()
            conversation = Conversation(kind=ConversationType.PRIVATE, created_by=user.id)
            db.add(conversation)
            db.flush()
            db.add_all([
                ConversationMember(conversation_id=conversation.id, user_id=user.id),
                ConversationMember(conversation_id=conversation.id, user_id=peer.id),
            ])
            db.commit()
            conversation_id = conversation.id
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert login.status_code == 200
        with client.websocket_connect(f"/api/v2/ws/conversations/{conversation_id}") as websocket:
            websocket.send_json({"type": "hello", "version": "v2"})
            assert websocket.receive_json() == {"type": "ready", "version": "v2", "conversation_id": conversation_id}
            websocket.send_json({"type": "ping"})
            assert websocket.receive_json() == {"type": "pong"}
            websocket.send_json({"type": "typing", "active": True})
            typing = websocket.receive_json()
            assert typing["type"] == "typing"
            assert typing["active"] is True
            websocket.send_json({"type": "message", "body": "Live-Test"})
            message = websocket.receive_json()
            assert message["type"] == "message"
            assert message["message"]["body"] == "Live-Test"


def test_v2_websocket_is_closed_after_session_revocation() -> None:
    password = "websocket-revoke-password-123"
    username = "ws-revoke-" + uuid4().hex[:8]
    email = f"{username}@example.com"
    with TestClient(app) as first_client:
        with SessionLocal() as db:
            user = User(username=username, email=email, password_hash=hash_password(password), email_verified=True)
            peer = User(username=username + "-peer", email=f"{username}-peer@example.com", password_hash=hash_password(password), email_verified=True)
            db.add_all([user, peer])
            db.flush()
            conversation = Conversation(kind=ConversationType.PRIVATE, created_by=user.id)
            db.add(conversation)
            db.flush()
            db.add_all([
                ConversationMember(conversation_id=conversation.id, user_id=user.id),
                ConversationMember(conversation_id=conversation.id, user_id=peer.id),
            ])
            db.commit()
            conversation_id = conversation.id
        assert first_client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        with TestClient(app) as second_client:
            assert second_client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
            with first_client.websocket_connect(f"/api/v2/ws/conversations/{conversation_id}") as websocket:
                websocket.send_json({"type": "hello", "version": "v2"})
                assert websocket.receive_json()["type"] == "ready"
                assert second_client.post("/api/v1/auth/sessions/revoke-others").json()["revoked"] == 1
                websocket.send_json({"type": "ping"})
                try:
                    websocket.receive_json()
                    raise AssertionError("Der widerrufene WebSocket wurde nicht geschlossen.")
                except WebSocketDisconnect as error:
                    assert error.code == 4401


def test_v2_websocket_can_reconnect_after_clean_disconnect() -> None:
    password = "websocket-reconnect-password-123"
    username = "ws-reconnect-" + uuid4().hex[:8]
    email = f"{username}@example.com"
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = User(username=username, email=email, password_hash=hash_password(password), email_verified=True)
            peer = User(username=username + "-peer", email=f"{username}-peer@example.com", password_hash=hash_password(password), email_verified=True)
            db.add_all([user, peer])
            db.flush()
            conversation = Conversation(kind=ConversationType.PRIVATE, created_by=user.id)
            db.add(conversation)
            db.flush()
            db.add_all([
                ConversationMember(conversation_id=conversation.id, user_id=user.id),
                ConversationMember(conversation_id=conversation.id, user_id=peer.id),
            ])
            db.commit()
            conversation_id = conversation.id
        assert client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        for _ in range(2):
            with client.websocket_connect(f"/api/v2/ws/conversations/{conversation_id}") as websocket:
                websocket.send_json({"type": "hello", "version": "v2"})
                assert websocket.receive_json() == {"type": "ready", "version": "v2", "conversation_id": conversation_id}
                websocket.send_json({"type": "ping"})
                assert websocket.receive_json() == {"type": "pong"}
