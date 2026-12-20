# 03 — Tests manuels : fonctionnalités et questionnaire bêta

> Spec : [03 Fonctionnalités et questionnaire bêta](../specs/03_fonctionnalites-beta.md).
> Préparation : [00](00_preparation.md).

La fonctionnalité `import.polar` sert d'exemple. Rien n'est à saisir.

## Démarrer

```bash
source docs/tests-manuels/fonctions.sh
stack_start && api_start                     # {"status":"ok",…}
ETAT=$(sql "SELECT state FROM cardioanalysis.features WHERE key='import.polar'")   # remis à la fin
admin_creer; compte_creer

F=$API/v1/admin/features
etat() { appel_admin -X PUT $F/$1 -H "$CT" -d "{\"state\":\"$2\"}"; }
menu() { appel $API/v1/me/features; }
essayer() { appel $API/v1/imports/preview -F file=@README.md; }   # 422 si ouverte : le README n'est pas une mesure
Q=$API/v1/me/beta-survey
VQ=$(sql "SELECT value #>> '{}' FROM cardioanalysis.app_settings WHERE key='survey_version'")
repondre() { appel -X PUT $Q -H "$CT" -d "{\"version\":\"${2:-$VQ}\",\"answers\":$1}"; }
```

## 1. Fonctionnalités

```bash
etat import.polar off                        # 200
essayer                                      # FCT-01 : 403 feature_disabled
etat import.polar admin                      # 200
essayer                                      # FCT-01 : 403
appel_admin $API/v1/me/features | grep -c import.polar   # FCT-01, 07 : 1
etat import.polar beta                       # 200
essayer                                      # FCT-01, 03 : 422 unsupported_format, donc ouverte
menu                                         # FCT-07 : import.polar, beta true
appel_admin -X PUT $F/import.polar/overrides/$TEST_ID -H "$CT" -d '{"enabled":false}'   # 200
essayer                                      # FCT-02 : 403 malgré l'état beta
appel_admin -X DELETE $F/import.polar/overrides/$TEST_ID   # 204
essayer                                      # FCT-02 : 422, ouverte à nouveau
etat data.export off                         # FCT-04 : 409 feature_locked
appel_admin -X PUT $F/data.export/overrides/$TEST_ID -H "$CT" -d '{"enabled":false}'    # FCT-04 : 409
appel $F                                     # FCT-07 : 403 admin_only
JOURNAL="SELECT count(*) FROM cardioanalysis.audit_log WHERE action='feature.update' AND actor_id='$ADMIN_ID'"
sql "$JOURNAL"; etat import.polar beta > /dev/null; sql "$JOURNAL"   # FCT-08 : même nombre deux fois
```

## 2. Questionnaire

```bash
jeton
appel $Q                                     # response null
repondre '{}' 2000-01                        # FCT-10 : 422 survey_version_mismatch
repondre '{"source":"tiktok","age":42}' | tail -c 4                     # FCT-10 : 422
repondre '{"goals":["recovery","progress","curiosity"]}' | tail -c 4    # FCT-11 : 422
repondre '{"sensors":["none","sports_watch"]}' | tail -c 4              # FCT-11 : 422
repondre '{"source":"linkedin","source_other":"Salon"}' | tail -c 4     # FCT-11 : 422
repondre '{"source":"linkedin","sports":["trail"]}'     # FCT-12 : 200, updated_at null
repondre '{"practice":"leisure"}'            # FCT-12 : 200, seulement practice, même submitted_at
appel $API/v1/me | grep -c leisure           # 0 : pas dans le compte
appel_admin $API/v1/admin/accounts/$TEST_ID | grep -c leisure           # FCT-14 : 1
appel -X DELETE $Q                           # FCT-13 : 204
appel -X DELETE $Q                           # FCT-13 : 204
appel $Q                                     # FCT-13, 14 : response null
```

## Nettoyer et arrêter

```bash
etat import.polar "$ETAT"                    # 200
compte_supprimer; admin_supprimer            # 204 et 0 compte restant, deux fois
api_stop; stack_stop                         # aucun conteneur « identity » dans la liste
```

## Dernier passage

| Date | Version | Résultat |
|---|---|---|
| 2026-12-20 | 0.4.0 en cours | tout conforme |
