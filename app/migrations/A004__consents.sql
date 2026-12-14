-- History of the user's agreements (GDPR art. 7.1: proof of consent).
-- Append only: a change adds a row, no row is ever updated (enforced by the
-- trigger below). The current state of a consent is its latest row.
-- Rows go away with the account (ON DELETE CASCADE): right to erasure.
-- recorded_at is the server's time, never a time sent by the client.
CREATE TABLE consents (
    id           BIGSERIAL   PRIMARY KEY,
    user_id      UUID        NOT NULL REFERENCES accounts (user_id) ON DELETE CASCADE,
    consent_type TEXT        NOT NULL
                 CHECK (consent_type IN
                        ('age_18', 'terms', 'health_data', 'contact', 'newsletter')),
    version      TEXT        NOT NULL CHECK (char_length(version) BETWEEN 1 AND 20),
    granted      BOOLEAN     NOT NULL,
    recorded_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    source       TEXT        NOT NULL
                 CHECK (source IN ('signup', 'profile', 'reconsent'))
);

-- Latest row per user and type; id breaks ties within one transaction
CREATE INDEX consents_user_type_idx
    ON consents (user_id, consent_type, recorded_at DESC, id DESC);

CREATE FUNCTION consents_refuse_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'consents rows are never updated: add a new row instead';
END;
$$;

CREATE TRIGGER consents_append_only
    BEFORE UPDATE ON consents
    FOR EACH ROW EXECUTE FUNCTION consents_refuse_update();
