# 02 — Tests manuels : accords et données personnelles

> Spec : [02 Accords et données personnelles](../specs/02_accords-et-donnees.md).
> Préparation : [00](00_preparation.md).

Rien n'est à saisir.

## Démarrer

```bash
source docs/tests-manuels/fonctions.sh
stack_start && api_start                     # {"status":"ok",…}
reglage_garder consent_versions              # remis à la fin
admin_creer; compte_creer

ACC=$API/v1/me/consents
V=$(sql "SELECT value ->> 'terms' FROM cardioanalysis.app_settings WHERE key='consent_versions'")
repondre() { appel $ACC -H "$CT" -d "{\"type\":\"$1\",\"granted\":$2,\"version\":\"$3\"}"; }
historique() { sql "SELECT consent_type, version, granted, source FROM cardioanalysis.consents WHERE user_id='$TEST_ID' ORDER BY id"; }
PROFIL='{"primary_protocol":"resting","load_method":"hrv","sex":null,"birth_year":1990,"height_cm":null,"weight_kg":null,"hr_max":190,"hr_rest":50}'
enregistrer() { appel -X PUT $API/v1/me/profile -H "$CT" -d "$PROFIL"; }
```

## 1. Accords

```bash
appel $ACC                                   # 5 documents, jamais répondus (granted null)
repondre terms true 2000-01                  # ACC-02 : 422 consent_version_mismatch
repondre terms true "$V"                     # ACC-01 : 200
repondre terms true "$V"                     # ACC-06 : 200
repondre terms false "$V"                    # ACC-05 : 409 use_account_deletion
accord newsletter                            # 200
repondre newsletter false "$(sql "SELECT value ->> 'newsletter' FROM cardioanalysis.app_settings WHERE key='consent_versions'")"   # ACC-04 : 200
historique                                   # ACC-01, 06 : 3 lignes, terms une seule fois
```

## 2. Accords obligatoires pour enregistrer

```bash
enregistrer                                  # ACC-08 : 403 consent_required, age_18
accord age_18                                # 200
enregistrer                                  # ACC-08 : 403 consent_required, health_data
accord health_data                           # 200
enregistrer                                  # ACC-08 : 200
```

## 3. Nouvelle version d'un document

```bash
sql "UPDATE cardioanalysis.app_settings SET value = value || '{\"terms\":\"2099-01\",\"health_data\":\"2099-01\"}' WHERE key='consent_versions'"
appel $ACC | grep -o '"up_to_date":[a-z]*' | sort | uniq -c   # ACC-03 : 2 true (age_18, newsletter)
enregistrer                                  # ACC-08 : 200, l'ancien accord suffit
repondre terms true 2099-01                  # ACC-03 : 200
historique | tail -1                         # ACC-03 : reconsent
reglage_remettre consent_versions            # UPDATE 1
```

## 4. Suppression

```bash
jeton; ID=$TEST_ID
lignes() { for t in accounts consents user_profiles; do sql "SELECT '$t', count(*) FROM cardioanalysis.$t WHERE user_id='$ID'"; done; }
lignes                                       # accounts 1, consents 6, user_profiles 1
appel -X DELETE $API/v1/me                   # ACC-09 : 204
lignes                                       # ACC-10 : 0 partout
appel $API/v1/me                             # 403 : le jeton ne recrée pas le compte
appel -X DELETE $API/v1/me                   # ACC-12 : 204
[ -z "$(_jeton_de "$TEST_EMAIL" "$TEST_PASS")" ] && echo "connexion impossible"   # ACC-10
sql "SELECT actor_id = target::uuid, details FROM cardioanalysis.audit_log WHERE action='account.delete' AND target='$ID' ORDER BY id LIMIT 1"   # ACC-14 : by self, nombre de lignes, ni nom ni e-mail
compte_creer
appel_admin -X DELETE $API/v1/admin/accounts/$TEST_ID   # ACC-09 : 204
```

## Nettoyer et arrêter

```bash
reglage_remettre consent_versions            # UPDATE 1
admin_supprimer                              # 204, puis 0 compte restant
api_stop; stack_stop                         # 0 service encore démarré
```

## Dernier passage

| Date | Version | Résultat |
|---|---|---|
| 2026-12-20 | 0.4.0 en cours | tout conforme |
