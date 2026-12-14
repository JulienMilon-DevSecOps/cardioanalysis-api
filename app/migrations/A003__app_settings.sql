-- Application settings: one row per key, the value is JSON.
-- Read by the API on each request that needs them, so that a change applies at
-- once without a restart. updated_by is the administrator who made the last
-- change (NULL when set by a migration or by hand).
CREATE TABLE app_settings (
    key        TEXT        PRIMARY KEY,
    value      JSONB       NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by UUID
);

-- Version in force of each document that needs the user's agreement (terms,
-- privacy notice, health data consent, contact and newsletter wording).
-- A consent is only accepted for the version in force (app/services/consents.py).
-- "2026-12" is a placeholder until the real texts are written.
INSERT INTO app_settings (key, value) VALUES (
    'consent_versions',
    '{"age_18": "2026-12", "terms": "2026-12", "health_data": "2026-12",
      "contact": "2026-12", "newsletter": "2026-12"}'
);
