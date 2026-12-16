-- Optional beta survey: one answer set per user, kept apart from the account
-- (GDPR art. 5, data minimisation) and without any health question. Used for
-- the beta statistics, always aggregated.
-- answers is checked by the API against the survey version in force
-- (app/services/beta_survey.py) before it is written.
-- The row goes away with the account (ON DELETE CASCADE): right to erasure.
CREATE TABLE beta_survey_responses (
    user_id        UUID        PRIMARY KEY
                   REFERENCES accounts (user_id) ON DELETE CASCADE,
    survey_version TEXT        NOT NULL
                   CHECK (char_length(survey_version) BETWEEN 1 AND 20),
    answers        JSONB       NOT NULL CHECK (jsonb_typeof(answers) = 'object'),
    submitted_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ
);

-- Version of the survey shown to the users (questions of the 2026-12 version:
-- see app/services/beta_survey.py)
INSERT INTO app_settings (key, value) VALUES ('survey_version', '"2026-12"');
