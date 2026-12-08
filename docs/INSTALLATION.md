# Installation

Copy `.env.example` to `.env`; production secrets must come from a secret manager.

`docker compose up --build` starts PostgreSQL, Redis, the API, and the frontend.

Foundation endpoints: `GET /health/live`, `GET /health/ready`, and `GET /api/v1/meta`.

Before production, add TLS termination, email delivery, S3 storage, malware scanning, backups, restore testing, and managed secret configuration.

For a local auth test, copy `.env.example` to `.env`, change `OWNER_PASSWORD`, and start the API. The verification token is currently returned only through the application service/database integration; an SMTP provider and verification-email worker are part of the next phase. The server still enforces the verification flag before admin approval.
