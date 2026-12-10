from datetime import date, datetime
from typing import Annotated
from pydantic import BaseModel, BeforeValidator, EmailStr, Field, TypeAdapter, model_validator
from backend.app.auth.age import age_group_for, requires_parental_consent

_EMAIL_ADAPTER = TypeAdapter(EmailStr)


def validate_original_email(value: object) -> str:
    raw = str(value)
    _EMAIL_ADAPTER.validate_python(raw)
    return raw


OriginalEmail = Annotated[str, BeforeValidator(validate_original_email)]

class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    email: OriginalEmail
    password: str = Field(min_length=12, max_length=128)
    password_confirmation: str
    accept_terms: bool
    accept_privacy: bool
    accept_youth_safety: bool
    birth_date: date
    parent_email: OriginalEmail | None = None

    @model_validator(mode="after")
    def validate_registration(self):
        if self.password != self.password_confirmation:
            raise ValueError("Passwörter stimmen nicht überein.")
        if not self.accept_terms:
            raise ValueError("Datenschutz und Nutzungsbedingungen müssen akzeptiert werden.")
        if not self.accept_privacy:
            raise ValueError("Die Datenschutzerklärung muss akzeptiert werden.")
        if not self.accept_youth_safety:
            raise ValueError("Die Jugendschutzregeln müssen akzeptiert werden.")
        age_group = age_group_for(self.birth_date)
        if requires_parental_consent(age_group.value) and not self.parent_email:
            raise ValueError("Für Nutzer unter 16 Jahren ist eine Eltern-E-Mail erforderlich.")
        if self.parent_email and str(self.parent_email).casefold() == str(self.email).casefold():
            raise ValueError("Die Eltern-E-Mail muss sich von der Nutzer-E-Mail unterscheiden.")
        return self

class LoginRequest(BaseModel):
    email: OriginalEmail
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)
    password_confirmation: str

    @model_validator(mode="after")
    def validate_password_change(self):
        if self.new_password != self.password_confirmation:
            raise ValueError("Passwörter stimmen nicht überein.")
        if self.current_password == self.new_password:
            raise ValueError("Das neue Passwort muss sich vom aktuellen unterscheiden.")
        return self

class RegistrationResponse(BaseModel):
    id: int
    status: str
    expires_at: datetime
    message: str
    verification_url: str | None = None
    parental_consent_url: str | None = None

class UserResponse(BaseModel):
    id: int
    username: str
    email: EmailStr
    role: str
    email_verified: bool
    age_group: str = "ADULT_18_PLUS"
    parental_consent_verified: bool = False
