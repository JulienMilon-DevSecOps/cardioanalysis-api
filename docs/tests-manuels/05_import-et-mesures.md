# 05 — Tests manuels : import et mesures

> Spec : [05 Import et mesures](../specs/05_import-et-mesures.md). Préparation :
> [00](00_preparation.md).

Les enregistrements viennent des exemples publics de cardiolab. Rien n'est à saisir.

## Démarrer

```bash
source docs/tests-manuels/fonctions.sh
stack_start && api_start                     # {"status":"ok",…}
compte_creer                                 # 200, compte créé, jeton non vide

EX=$(uv run python -c 'import cardiolab.datasets as d, os; print(os.path.dirname(d.__file__))')
REPOS1=$EX/resting/2026-04-24.txt; REPOS2=$EX/resting/2026-04-25.txt
ORTHO=$EX/orthostatic/2026-05-17.txt; ORTHO2=$EX/orthostatic/2026-07-13.txt
T=$(mktemp -d)

apercu() { appel $API/v1/imports/preview -F "file=@$1"; }
importer() { appel $API/v1/imports -F "file=@$1" -F protocol=resting -F "date=$2" "${@:3}"; }
importer_test() { appel $API/v1/imports -F "file=@$1" -F protocol=orthostatic -F "date=$2" "${@:3}"; }
mesures() { sql "SELECT date, score FROM cardioanalysis.hrv_features WHERE user_id='$TEST_ID' ORDER BY date"; }
tests_ortho() { sql "SELECT date, readiness_score, score FROM cardioanalysis.hrv_orthostatic WHERE user_id='$TEST_ID' ORDER BY date"; }
```

## 1. Aperçu

```bash
fonctionnalite import.polar false
apercu "$REPOS1"                             # IMP-01 : 403 feature_disabled
fonctionnalite import.polar true
apercu "$REPOS1"                             # IMP-02, 09, 10 : 200, resting, date null
apercu "$ORTHO"                              # IMP-09 : 200, orthostatic
cp "$REPOS1" "$T/mesure.jpg"
apercu "$T/mesure.jpg"                       # IMP-04 : 200, l'extension ne compte pas
apercu README.md                             # IMP-04 : 422 unsupported_format
: > "$T/vide.txt"; apercu "$T/vide.txt"      # IMP-04 : 422 unreadable_file
head -c 11000000 /dev/zero > "$T/gros.txt"
apercu "$T/gros.txt"                         # IMP-05 : 413 file_too_large
yes 800 | head -10001 > "$T/long.txt"
apercu "$T/long.txt"                         # IMP-06 : 422 recording_too_long
mesures                                      # IMP-08 : rien
```

## 2. Import refusé

```bash
importer "$REPOS1" 2026-01-10                # IMP-02 : 403 consent_required
accords_obligatoires                         # 200, trois fois
importer "$REPOS1" 2099-01-01                # IMP-13 : 422 future_date
head -30 "$REPOS1" > "$T/court.txt"
importer "$T/court.txt" 2026-01-10           # IMP-14 : 422 recording_too_short
yes 800 | head -300 > "$T/plat.txt"
importer "$T/plat.txt" 2026-01-10            # IMP-15 : 422 unusable_signal
appel $API/v1/imports -F "file=@$REPOS1" -F protocol=coherence -F date=2026-01-10 -o /dev/null   # IMP-12 : 422
importer_test "$REPOS1" 2026-01-10           # IMP-25 : 422 phases_not_detected
head -450 "$ORTHO" > "$T/debout-court.txt"
importer_test "$T/debout-court.txt" 2026-01-10   # IMP-26 : 422 phases_not_detected
mesures; tests_ortho                         # rien
```

## 3. Import et remplacement

```bash
importer "$REPOS1" 2026-01-10                # IMP-19 : 201, score 50
importer "$REPOS2" 2026-01-10                # IMP-16 : 409 measurement_exists, avec la première mesure
importer "$REPOS2" 2026-01-10 -F replace=true   # IMP-17 : 200, autre rmssd
sql "SELECT beat_count, coalesce(source_file, 'aucun nom') FROM cardioanalysis.hrv_raw_sessions WHERE user_id='$TEST_ID'"   # IMP-07, 18 : 1 ligne, aucun nom
ls /tmp/recording-* 2>/dev/null | wc -l      # IMP-07 : 0
```

## 4. Scores des jours suivants

```bash
jeton
J=11; for f in "$EX"/resting/*.txt "$EX"/resting/*.txt; do importer "$f" 2026-01-$J > /dev/null; J=$((J+1)); done
mesures > "$T/avant"; wc -l < "$T/avant"     # 13
importer "$REPOS1" 2026-01-15 -F replace=true -o /dev/null    # 200
mesures > "$T/apres"
diff "$T/avant" "$T/apres"                   # IMP-20 : aucun changement avant le 15, des scores changés ensuite
```

## 5. Test orthostatique

```bash
jeton
mesures > "$T/avant"
importer_test "$ORTHO" 2026-01-15            # IMP-12, 16, 27, 29, 30, 31 : 201 alors qu'une mesure au repos existe ce jour-là ; score 50, standing_score, hr_rise "usual" avec 5 et 30
importer_test "$ORTHO2" 2026-01-15           # IMP-16 : 409, avec le premier test
importer_test "$ORTHO2" 2026-01-15 -F replace=true   # IMP-17, 30 : 200, hr_rise "high"
J=16; for f in "$EX"/orthostatic/*.txt; do importer_test "$f" 2026-01-$J > /dev/null; J=$((J+1)); done
tests_ortho > "$T/tests-avant"; wc -l < "$T/tests-avant"      # 11
importer_test "$ORTHO" 2026-01-18 -F replace=true -o /dev/null    # 200
tests_ortho > "$T/tests-apres"
diff "$T/tests-avant" "$T/tests-apres"       # IMP-20 : le 18 change ; ensuite, seul le premier score change
mesures | diff "$T/avant" -                  # IMP-28 : aucune différence
```

## 6. Liste, détail et suppression

```bash
jeton
liste() { appel "$API/v1/measurements?$1" "${@:2}"; }
liste | grep -o '"total":[0-9]*'             # IMP-35 : 24 (13 au repos, 11 tests)
liste "protocol=orthostatic&from=2026-01-16&to=2026-01-17" | grep -o '"date":"[0-9-]*"'   # IMP-35 : le 17, puis le 16
liste "limit=2&offset=1" | grep -o '"date":"[0-9-]*"\|"total":[0-9]*'   # IMP-35, 36 : le 24 et le 23, total 24
liste "limit=101" -o /dev/null               # IMP-36 : 422
liste "from=2026-02-01&to=2026-01-01"        # IMP-35 : 422 invalid_period
appel $API/v1/measurements/resting/2026-01-15 | grep -o '"spectral_method":"[a-z]*"\|"sampen":[0-9.]*'   # IMP-38 : lomb, une valeur
appel $API/v1/measurements/orthostatic/2026-01-15 | grep -o '"metrics"\|"changes"\|"interpretation"' | sort | uniq -c   # IMP-38 : 2 metrics, 1 changes, aucune interpretation
mesures > "$T/avant"
appel -X DELETE $API/v1/measurements/resting/2026-01-15   # IMP-39 : 204
mesures | diff "$T/avant" -                  # IMP-40 : le 15 disparaît, des scores changés ensuite, aucun avant
sql "SELECT count(*) FROM cardioanalysis.hrv_raw_sessions WHERE user_id='$TEST_ID' AND session_date='2026-01-15' AND protocol='resting'"   # IMP-39 : 0
tests_ortho | grep -c 2026-01-15             # IMP-39 : 1, le test du même jour reste
appel -X DELETE $API/v1/measurements/resting/2026-01-15   # IMP-41 : 404 measurement_not_found
fonctionnalite import.polar false
liste "" -o /dev/null                        # IMP-33 : 200, l'import fermé
fonctionnalite import.polar true
sql "SELECT count(*) FROM cardioanalysis.audit_log WHERE actor_id='$TEST_ID'"   # ACC-17 : 0
grep -c 'HTTP/1.1"' "$JOURNAL_API"           # ACC-16 : une ligne par requête, une soixantaine
grep 'HTTP/1.1"' "$JOURNAL_API" | grep -c "127.0.0.1\|$TEST_ID\|2026-01-"   # ACC-16 : 0, ni adresse, ni identifiant, ni date de mesure
grep measurements "$JOURNAL_API" | tail -2   # ACC-16 : heure, "DELETE /v1/measurements/{protocol}/{day} HTTP/1.1" 404 Not Found, puis "GET /v1/measurements HTTP/1.1" 200 OK
```

## 7. Graphiques d'une mesure

```bash
jeton
serie() { appel "$API/v1/measurements/$1/series?$2" -o "$T/serie.json"; }
voir() { python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); print({k: len(v) if isinstance(v, list) else v for k, v in d.items()})' "$T/serie.json"; }
valeur() { appel "$API/v1/measurements/$1" | grep -o "\"$2\":[0-9.]*"; }
serie resting/2026-01-16 kind=rr; voir       # IMP-43, 45 : 200 ; autant de t que de values, ms, phases None
valeur resting/2026-01-16 duration_sec       # IMP-45 : la même durée que duration_sec
serie resting/2026-01-16 kind=spectrum; voir    # IMP-46 : freqs jusqu'à 0,4 Hz, bandes vlf, lf, hf
valeur resting/2026-01-16 lf; valeur resting/2026-01-16 hf   # IMP-44 : les puissances lf et hf de band_powers
serie orthostatic/2026-01-15 kind=hr; voir   # IMP-45 : bpm, phases supine, transition, standing
serie orthostatic/2026-01-15 "kind=poincare&phase=standing"; voir   # IMP-47 : phase standing, un point de moins que de battements debout
valeur orthostatic/2026-01-15 sd1            # IMP-44 : supine puis standing ; celui de standing égale sd1 ci-dessus
appel "$API/v1/measurements/resting/2026-01-16/series?kind=spectrum&phase=supine"   # IMP-47 : 422 phase_not_available
appel "$API/v1/measurements/orthostatic/2026-01-15/series?kind=rr&phase=standing"   # IMP-47 : 422 phase_not_available
appel "$API/v1/measurements/resting/2026-01-15/series?kind=rr"   # IMP-42 : 404 measurement_not_found, supprimée plus haut
grep series "$JOURNAL_API" | tail -1         # ACC-16 : "GET /v1/measurements/{protocol}/{day}/series?… HTTP/1.1" 404 Not Found
```

## 8. Fichiers Garmin (.fit)

Les fichiers sont fabriqués par `tests/fit_files.py`, avec des battements inventés.

```bash
jeton
FIT=$T/fit; mkdir -p "$FIT"
uv run python - "$FIT" <<'PY'
import random, sys
from tests.fit_files import fit_file
r = random.Random(1); repos = [r.randint(850, 950) for _ in range(330)]
test = repos + [r.randint(690, 710) for _ in range(420)]
fichiers = {"repos": fit_file(repos), "test": fit_file(test), "course": fit_file(repos, sport="running"),
            "velo": fit_file([], sport="cycling"), "sans-rr": fit_file([]), "abime": fit_file(repos)[:300]}
for nom, data in fichiers.items():
    open(f"{sys.argv[1]}/{nom}.fit", "wb").write(data)
PY
sql "SELECT count(*) FROM cardioanalysis.features WHERE key='import.garmin_csv'"   # IMP-55 : 0
fonctionnalite import.garmin_fit false
apercu "$FIT/repos.fit"                      # IMP-01 : 403 feature_disabled
apercu "$REPOS1" | grep -o '"format":"[a-z_]*"'   # IMP-01 : rr_text, import.polar reste ouverte
fonctionnalite import.garmin_fit true
apercu "$FIT/repos.fit"                      # IMP-04, 49, 52 : 200, garmin_fit, resting, date 2026-01-15
apercu "$FIT/test.fit" | grep -o '"suggested_type":"[a-z]*"'   # IMP-49 : orthostatic
apercu "$FIT/course.fit" | grep -o '"suggested_type":"[a-z]*"\|"n_beats":[0-9]*'   # IMP-50 : workout, 330
apercu "$FIT/velo.fit"                       # IMP-50 : 200, workout, n_beats 0, quality null
apercu "$FIT/sans-rr.fit"                    # IMP-51 : 422 no_rr_intervals
apercu "$FIT/abime.fit"                      # IMP-54 : 422 unreadable_file
cp "$FIT/repos.fit" "$FIT/gros.fit"; head -c 1100000 /dev/zero >> "$FIT/gros.fit"
apercu "$FIT/gros.fit"                       # IMP-53 : 413 file_too_large, max_size_mb 1
importer "$FIT/course.fit" 2026-02-01        # IMP-50 : 422 workout_not_supported
importer "$FIT/repos.fit" 2026-02-01         # IMP-49 : 201, resting
importer_test "$FIT/test.fit" 2026-02-01     # IMP-49 : 201, orthostatic
sql "SELECT count(*) FROM cardioanalysis.hrv_raw_sessions WHERE user_id='$TEST_ID' AND session_date='2026-02-01'"   # IMP-49 : 2
```

## Nettoyer et arrêter

```bash
compte_supprimer                             # 204, puis 0 compte restant
rm -rf "$T"
api_stop; stack_stop                         # 0 service encore démarré
```

## Dernier passage

| Date | Version | Résultat |
|---|---|---|
| 2026-12-20 | 0.4.0 en cours | tout conforme |
