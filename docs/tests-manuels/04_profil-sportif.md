# 04 — Tests manuels : profil sportif

> Spec : [04 Profil sportif](../specs/04_profil-sportif.md). Préparation :
> [00](00_preparation.md).

Rien n'est à saisir.

## Démarrer

```bash
source docs/tests-manuels/fonctions.sh
stack_start && api_start                     # {"status":"ok",…}
compte_creer                                 # compte approuvé, jeton non vide

profil() {                                   # <mesure> <méthode> <année|null> <poids> <FC max|null> <FC repos>
  appel -X PUT $API/v1/me/profile -H "$CT" -d "{\"primary_protocol\":\"$1\",\"load_method\":\"$2\",\"sex\":\"male\",\"birth_year\":$3,\"height_cm\":180,\"weight_kg\":$4,\"hr_max\":$5,\"hr_rest\":$6}"; }
```

## 1. Enregistrer

```bash
profil resting hrv 1990 75 190 50            # PRF-01 : 403 consent_required
accords_obligatoires                         # 200, trois fois
profil resting hrv 1990 75 190 50            # PRF-06 : 200, hr_max_used 190, provided
profil resting hrv 1990 75 null 50           # PRF-04 : 200, hr_max null, hr_max_used estimé, tanaka
sql "SELECT coalesce(hr_max::text, 'vide') FROM cardioanalysis.user_profiles WHERE user_id='$TEST_ID'"   # PRF-05 : vide
profil resting hrv null 75 null 50           # PRF-04 : 200, hr_max_used null
```

## 2. Valeurs refusées

```bash
appel -X PUT $API/v1/me/profile -H "$CT" -d '{"primary_protocol":"resting","load_method":"hrv"}' | tail -c 4   # PRF-02 : 422
profil resting hrv 1990 75 300 50 | tail -c 4      # PRF-03 : 422
profil resting hrv 2020 75 190 50 | tail -c 4      # PRF-03 : 422, moins de 18 ans
profil resting hrv 1990 75 110 115 | tail -c 4     # PRF-03 : 422, repos au-dessus de la maximale
appel $API/v1/me                             # PRF-03 : profil inchangé, hr_max null
```

## 3. Recalcul des charges

La séance dure une heure, avec un effort de 6 et sans fréquence cardiaque.

```bash
charge() { sql "SELECT coalesce(trimp::text, 'en attente') FROM cardioanalysis.hrv_training_sessions WHERE user_id='$TEST_ID'"; }
profil resting rpe 1990 75 190 50            # PRF-10 : 200, aucune séance
sql "INSERT INTO cardioanalysis.hrv_training_sessions (activity_id, user_id, date, duration_min, rpe, trimp) VALUES ('essai-$TEST_ID', '$TEST_ID', '2026-01-01', 60, 6, 360)"
profil resting banister 1990 75 190 50       # PRF-09 : 409 recalculation_required, total 1, changed 0, cleared 1
charge                                       # PRF-09 : 360
profil resting rpe 1991 72 190 50            # PRF-08 : 200, poids 72
profil orthostatic rpe 1990 72 190 50        # PRF-10 : 200, sans effet sur la méthode rpe
appel -X PUT "$API/v1/me/profile?recalculate=true" -H "$CT" -o /dev/null -d '{"primary_protocol":"resting","load_method":"banister","sex":"male","birth_year":1990,"height_cm":180,"weight_kg":72,"hr_max":190,"hr_rest":50}'   # PRF-09 : 200
charge                                       # PRF-07 : en attente
profil resting rpe 1990 72 190 50            # PRF-10 : 200, rien à confirmer
charge                                       # PRF-11 : 360
```

## Nettoyer et arrêter

```bash
compte_supprimer                             # 204, puis 0 compte restant
api_stop; stack_stop                         # 0 service encore démarré
```

## Dernier passage

| Date | Version | Résultat |
|---|---|---|
| 2026-12-21 | 0.4.0 | tout conforme |
