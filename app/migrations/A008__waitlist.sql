-- Waiting list of the beta (app/services/waitlist.py): addresses left while
-- registration is closed or full, to be told once it opens again.
--   email        normalised address (trimmed, lower case)
--   consent_at   last time the person asked to be told (renewed if asked again)
--   notified_at  sending in progress: set when the administrator notifies,
--                back to null if the e-mail could not leave
-- No account is linked to an address. An address is deleted as soon as its
-- e-mail has left, and at the latest after WAITLIST_RETENTION_DAYS (365 by
-- default) without a reopening (data minimisation).
CREATE TABLE waitlist (
    email       TEXT        PRIMARY KEY
                CHECK (char_length(email) BETWEEN 3 AND 254 AND email = lower(email)),
    consent_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    notified_at TIMESTAMPTZ
);

CREATE INDEX waitlist_consent_at_idx ON waitlist (consent_at);
