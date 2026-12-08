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
