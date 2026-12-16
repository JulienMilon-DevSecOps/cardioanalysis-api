-- Registration settings of the beta, in one value so that a change is atomic
-- and journaled once (app/services/registration.py):
--   open           the administrator's switch
--   closes_at      automatic closing date (ISO 8601, UTC), or null
--   max_accounts   cap on the accounts that hold a place (every status but
--                  rejected), or null for no cap
--   approval_mode  "manual": new accounts wait for approval;
--                  "auto": they are approved at once (email already verified)
-- Closed by default: opening is a decision of the administrator. Existing
-- accounts are not affected (the settings are only read when an account is
-- created, at the user's first call).
-- Keycloak's own registration switch is opened and closed by hand, alongside:
-- the API refuses the account anyway when its settings say closed or full.
INSERT INTO app_settings (key, value) VALUES (
    'registration',
    '{"open": false, "closes_at": null, "max_accounts": null,
      "approval_mode": "manual"}'
);
