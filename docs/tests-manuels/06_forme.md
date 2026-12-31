# 06 — Tests manuels : forme et export

> Specs : [06 Forme](../specs/06_forme.md), et [05](../specs/05_import-et-mesures.md) pour
> l'export (`IMP-56` à `IMP-60`). Préparation : [00](00_preparation.md).

Les enregistrements viennent des exemples publics de cardiolab. Rien n'est à saisir.

## Démarrer

```bash
source docs/tests-manuels/fonctions.sh
stack_start && api_start                     # {"status":"ok",…}
compte_creer                                 # 200, compte créé, jeton non vide
accords_obligatoires                         # 200, trois fois
fonctionnalite import.polar true

EX=$(uv run python -c 'import cardiolab.datasets as d, os; print(os.path.dirname(d.__file__))')
T=$(mktemp -d)
importer() { appel $API/v1/imports -o /dev/null -F "file=@$1" -F "protocol=$2" -F "date=2026-01-$3"; }
# remplir <type> <premier jour> <dernier jour> : une mesure par jour de janvier 2026
remplir() {
  local fichiers=("$EX/$1"/*.txt) jour
  for jour in $(seq -f %02g "$2" "$3"); do importer "${fichiers[$((10#$jour % ${#fichiers[@]}))]}" "$1" "$jour"; done | sort | uniq -c
}
# lire <route> <champs> : statut, puis seulement ces champs ; pour une liste, ceux de chaque point
lire() {
  appel "$API/v1/$1" -o "$T/r.json"
  python3 -c 'import json, sys
d = json.load(open(sys.argv[1])); d = d.get("detail", d)
for x in d.get("items", [d]): print("  ", *(f"{c}={x.get(c)}" for c in sys.argv[2].split(",")))' "$T/r.json" "$2"
}
```

## 1. Fonctionnalités

```bash
JANVIER="from=2026-01-01&to=2026-01-31"
fonctionnalite readiness false; fonctionnalite readiness.stability false
lire me/baseline code                        # FOR-07 : 403 feature_disabled
lire readiness/today code                    # FOR-07 : 403 feature_disabled
lire "readiness?$JANVIER" code               # FOR-07 : 403 feature_disabled
fonctionnalite readiness true
lire "monitoring?$JANVIER" code              # FOR-24 : 403 feature_disabled, alors que la forme est ouverte
fonctionnalite readiness.stability true
```

## 2. Normale et premier score personnel

```bash
NORMALE=ready,measurement_count,min_measurements,window_days,first_date,last_date,mean_rmssd
SCORE=score,zone,personal,quality,last
lire "me/baseline?date=2026-01-10" $NORMALE  # FOR-05 : 200, ready False, 0 mesure, valeurs None
lire "readiness/today?date=2026-01-10" $SCORE   # FOR-14 : 200, tout à None, personal False
remplir resting 1 6                          # 6 fois 201
lire "me/baseline?date=2026-01-06" $NORMALE  # FOR-02, 04 : 5 mesures (celle du 6 ne compte pas), ready False
lire "me/baseline?date=2026-01-07" $NORMALE  # FOR-04 : 6 mesures, ready True
lire "readiness/today?date=2026-01-06" $SCORE   # FOR-13 : score 50, normal, personal False
lire "readiness/today?date=2026-01-07" $SCORE   # FOR-14 : score None, last = la mesure du 6
remplir resting 7 7                          # 201
lire "readiness/today?date=2026-01-07" $SCORE,components,weights   # FOR-12, 13, 18 : 7e mesure, personal True, score différent de 50, last None
lire "me/baseline?date=2026-02-04" $NORMALE  # FOR-02 : 1 mesure, celle du 7 ; ready False
lire "me/baseline?date=2099-01-01" code      # FOR-09 : 422 future_date
lire "readiness/today?date=2099-01-01" code  # FOR-09 : 422 future_date
```

## 3. Historique du score

```bash
jeton
remplir resting 9 14                         # 6 fois 201 ; rien le 8
lire "readiness?$JANVIER" date,score,zone,personal,components   # FOR-15, 18 : 13 points, du 1er au 14 sans le 8 ; components None
lire "readiness?from=2026-01-07&to=2026-01-09&components=true" date,score,components   # FOR-16, 18 : le 7 et le 9, avec les composantes
lire "readiness?from=2025-01-01&to=2025-01-31" date   # FOR-15 : 200, aucun point
lire "readiness?from=2026-02-01&to=2026-01-01" code   # FOR-16 : 422 invalid_period
lire "readiness?from=2025-01-01&to=2026-01-02" code   # FOR-16 : 422 period_too_long
appel "$API/v1/readiness?from=2026-01-01" -o /dev/null   # FOR-16 : 422, la période est obligatoire
lire "readiness?$JANVIER" date,score > "$T/avant"
appel -X DELETE $API/v1/measurements/resting/2026-01-03   # 204
lire "readiness?$JANVIER" date,score | diff "$T/avant" -   # FOR-10 : le 3 disparaît, des scores changés ensuite, aucun avant
importer "$EX/resting/2026-04-24.txt" resting 03   # 201
```

## 4. Stabilité

```bash
lire "monitoring?$JANVIER" date,count_7d,mean_7d,cv_7d,state   # FOR-19, 21 : 13 points ; mean_7d dès le 3 ; state dès le 13 seulement
lire "monitoring?from=2026-01-14&to=2026-01-14" band,cv_threshold,state   # FOR-19, 20 : un point, les mêmes valeurs
lire "monitoring?from=2026-02-01&to=2026-01-01" code   # FOR-23 : 422 invalid_period
```

## 5. Mesure principale orthostatique

```bash
jeton
remplir orthostatic 20 22                    # 3 fois 201
lire "readiness?$JANVIER" date | wc -l       # FOR-11 : 14 (le statut et 13 points) : les tests n'y sont pas
appel -X PUT $API/v1/me/profile -H "$CT" -o /dev/null -d '{"primary_protocol":"orthostatic","load_method":"hrv","sex":"male","birth_year":1990,"height_cm":180,"weight_kg":75,"hr_max":190,"hr_rest":50}'   # 200
lire "readiness?$JANVIER" date,score,personal   # FOR-11 : les 3 tests seulement
lire "me/baseline?date=2026-01-23" protocol,measurement_count   # FOR-01 : orthostatic, 3
lire "monitoring?$JANVIER" date,state        # FOR-23 : les 3 tests, state None
```

## 6. Export CSV

```bash
jeton
fonctionnalite readiness false; fonctionnalite readiness.stability false; fonctionnalite import.polar false
D=$HOME/essai-export; mkdir -p "$D"
appel -D - "$API/v1/measurements/export.csv?protocol=resting" -o "$D/repos.csv" | grep -i "^HTTP\|disposition\|content-type"   # IMP-56, 60 : 200 sans fonctionnalité ouverte, text/csv, cardioanalysis-resting.csv
appel "$API/v1/measurements/export.csv?protocol=orthostatic" -o "$D/tests.csv"   # IMP-56 : 200
wc -l "$D"/*.csv                             # IMP-57 : 14 et 4, titres compris
head -2 "$D/repos.csv" | cut -c1-120         # IMP-58 : des « ; » et des virgules décimales, 2026-01-01 en premier
grep -c "$TEST_ID" "$D"/*.csv                # IMP-60 : 0 et 0
appel "$API/v1/measurements/export.csv"  -o /dev/null   # IMP-56 : 422, le type est obligatoire
echo "Ouvrir les deux fichiers de $D"
```

**À la main** : ouvrir les deux fichiers d'un double-clic dans **Excel** (en français), puis dans
**LibreOffice**. Attendu (IMP-58, IMP-59) : une valeur par colonne, des dates et des nombres
alignés à droite, aucune formule, aucun avertissement. LibreOffice affiche d'abord une fenêtre
d'import : choisir le point-virgule et la langue française.

## Nettoyer et arrêter

```bash
compte_supprimer                             # 204, puis 0 compte restant
rm -rf "$T" "$D"
api_stop; stack_stop                         # 0 service encore démarré
```

## Dernier passage

| Date | Version | Résultat |
|---|---|---|
| 2026-12-31 | 0.5.0 | tout conforme, ouverture dans Excel comprise |
