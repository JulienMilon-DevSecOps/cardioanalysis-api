-- Features that can be switched on and off without a deployment
-- (app/services/features.py). The state says who sees a feature:
--   off   nobody          admin  administrators only
--   beta  approved accounts, shown as beta      all  approved accounts
-- A per-account override (feature_overrides) wins over the state.
-- A locked feature always stays 'all' and takes no override: it is a right of
-- the user (data.export, GDPR art. 20), not a product choice.
-- Administration routes and the GDPR routes never depend on a feature.
CREATE TABLE features (
    key        TEXT        PRIMARY KEY
               CHECK (key ~ '^[a-z0-9_]+(\.[a-z0-9_]+)*$' AND char_length(key) <= 50),
    label      TEXT        NOT NULL CHECK (char_length(btrim(label)) BETWEEN 1 AND 100),
    state      TEXT        NOT NULL DEFAULT 'off'
               CHECK (state IN ('off', 'admin', 'beta', 'all')),
    requires   TEXT,
    locked     BOOLEAN     NOT NULL DEFAULT false,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (NOT locked OR state = 'all')
);

-- Exceptions for one account (e.g. a tester); deleted with the account
CREATE TABLE feature_overrides (
    user_id     UUID    NOT NULL REFERENCES accounts (user_id) ON DELETE CASCADE,
    feature_key TEXT    NOT NULL REFERENCES features (key) ON DELETE CASCADE,
    enabled     BOOLEAN NOT NULL,
    PRIMARY KEY (user_id, feature_key)
);

CREATE INDEX feature_overrides_key_idx ON feature_overrides (feature_key);

-- Initial list, aligned on the menu of the site. Every feature starts 'off'
-- and is opened when it ships (admin first, then beta). requires is for
-- information only.
INSERT INTO features (key, label, requires) VALUES
    ('readiness',            'Forme du jour',                       NULL),
    ('readiness.stability',  'Forme : stabilité',                   'cardiolab>=0.5.0'),
    ('alerts.anomaly',       'Alertes : anomalies',                 'cardiolab>=0.7.0'),
    ('training.sessions',    'Entraînement : séances et charge',    NULL),
    ('training.zones',       'Entraînement : zones',                'cardiolab>=0.6.0'),
    ('tests.orthostatic',    'Tests : orthostatique',               NULL),
    ('tests.coherence',      'Tests : cohérence cardiaque',         NULL),
    ('tests.vo2max',         'Tests : VO2max',                      NULL),
    ('tests.hrr',            'Tests : récupération cardiaque',      NULL),
    ('tests.drift',          'Tests : dérive cardiaque',            NULL),
    ('tests.thresholds',     'Tests : seuils',                      'cardiolab>=0.6.0'),
    ('tests.submax',         'Tests : sous-maximal',                'cardiolab>=0.6.0'),
    ('tests.autonomic',      'Tests : système nerveux autonome',    'cardiolab>=0.8.0'),
    ('import.polar',         'Import : Polar',                      NULL),
    ('import.garmin_fit',    'Import : Garmin (.fit)',              NULL),
    ('import.garmin_csv',    'Import : Garmin (.csv)',              NULL),
    ('import.hrv4training',  'Import : HRV4Training',               NULL),
    ('import.apple_health',  'Import : Apple Health',               NULL);

INSERT INTO features (key, label, state, locked) VALUES
    ('data.export', 'Exporter mes données', 'all', true);
