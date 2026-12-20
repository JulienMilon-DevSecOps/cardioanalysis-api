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
