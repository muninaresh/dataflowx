-- Login sessions. Only a SHA-256 hash of the token is stored, never the token itself.
-- Sessions belong to a user (global identity); the organisation is chosen per request
-- and checked against memberships.
BEGIN;
CREATE TABLE sessions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users(id),
    token_hash  text NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    revoked_at  timestamptz,
    CHECK (expires_at > created_at)
);
CREATE INDEX sessions_user ON sessions (user_id);
INSERT INTO schema_migrations (version) VALUES ('002_sessions');
COMMIT;
