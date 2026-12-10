from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.developer.center_models import PermissionDefinition, Skill, SkillCategory


PERMISSIONS = (
    ("CAN_APPROVE_DEVELOPER_SKILLS", "Skills freigeben", "Skill-Anträge prüfen und freigeben."),
    ("CAN_APPROVE_DEVELOPER_TASKS", "Aufgaben freigeben", "Developer-Aufgaben prüfen und freigeben."),
    ("CAN_ASSIGN_DEVELOPER_TASKS", "Aufgaben zuweisen", "Developer-Aufgaben anderen Teammitgliedern zuweisen."),
    ("CAN_CREATE_DEVELOPER_TASKS", "Aufgaben erstellen", "Eigene Developer-Aufgaben erstellen."),
    ("CAN_VIEW_DEVELOPER_AUDIT", "Developer-Audit lesen", "Developer-Center-Audit-Ereignisse einsehen."),
    ("CAN_MANAGE_DEVELOPER_PERMISSIONS", "Developer-Berechtigungen verwalten", "Berechtigungen vergeben und widerrufen."),
    ("CAN_MANAGE_WORKSPACES", "Workspaces verwalten", "Workspaces anderer Nutzer verwalten und überwachen."),
    ("CAN_TERMINATE_WORKSPACES", "Workspaces beenden", "Workspaces zwangsweise beenden oder isolieren."),
)

CATEGORIES = (
    ("backend", "Backend"),
    ("frontend", "Frontend"),
    ("infrastructure", "Infrastruktur"),
    ("quality", "Qualitätssicherung"),
)

SKILLS = (
    ("python", "backend", "Python", "Backend-Entwicklung mit Python."),
    ("fastapi", "backend", "FastAPI", "APIs, Authentifizierung und WebSockets mit FastAPI."),
    ("typescript", "frontend", "TypeScript", "Typisierte Frontend-Entwicklung."),
    ("react", "frontend", "React", "React-Komponenten und Benutzeroberflächen."),
    ("sql", "backend", "SQL / Datenbanken", "Datenmodellierung, SQL und Migrationen."),
    ("testing", "quality", "Testing", "Automatisierte Tests und Qualitätssicherung."),
    ("devops", "infrastructure", "DevOps", "Builds, Deployment und Betriebsautomatisierung."),
)


def seed_developer_center(db: Session) -> None:
    for code, name, description in PERMISSIONS:
        if not db.scalar(select(PermissionDefinition).where(PermissionDefinition.code == code)):
            db.add(PermissionDefinition(code=code, name=name, description=description))
    db.flush()
    category_ids: dict[str, int] = {}
    for slug, name in CATEGORIES:
        category = db.scalar(select(SkillCategory).where(SkillCategory.slug == slug))
        if not category:
            category = SkillCategory(slug=slug, name=name)
            db.add(category)
            db.flush()
        category_ids[slug] = category.id
    for slug, category_slug, name, description in SKILLS:
        if not db.scalar(select(Skill).where(Skill.slug == slug)):
            db.add(Skill(slug=slug, category_id=category_ids[category_slug], name=name, description=description))
    db.commit()
