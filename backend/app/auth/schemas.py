from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, model_validator

class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    password_confirmation: str
    accept_terms: bool

    @model_validator(mode="after")
    def validate_registration(self):
        if self.password != self.password_confirmation:
            raise ValueError("Passwörter stimmen nicht überein.")
        if not self.accept_terms:
            raise ValueError("Datenschutz und Nutzungsbedingungen müssen akzeptiert werden.")
        return self

class LoginRequest(BaseModel):
    email: EmailStr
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

class UserResponse(BaseModel):
    id: int
    username: str
    email: EmailStr
    role: str
    email_verified: bool
