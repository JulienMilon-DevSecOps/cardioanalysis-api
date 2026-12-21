-- The Garmin CSV export has an RR column: it is read as any CSV, under the
-- import.polar feature. The import.garmin_csv feature never opened anything.
-- Its overrides go with it (ON DELETE CASCADE); the audit journal keeps its
-- past entries, which only name the key.
DELETE FROM features WHERE key = 'import.garmin_csv';
