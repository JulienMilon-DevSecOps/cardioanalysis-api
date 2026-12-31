# 01 — Tests manuels : comptes et accès

> Spec : [01 Comptes et accès](../specs/01_comptes-et-acces.md). Préparation :
> [00](00_preparation.md).

Un administrateur jetable agit sur une personne jetable. Les e-mails restent dans Mailpit
(`http://localhost:8025`). Rien n'est à saisir.

## Démarrer

```bash
source docs/tests-manuels/fonctions.sh
stack_start && api_start                     # {"status":"ok",…}
reglage_garder registration                  # remis à la fin
admin_creer                                  # compte administrateur
identite_creer                               # utilisateur Keycloak, encore sans compte
mails_vider

INS=$API/v1/admin/settings/registration
inscriptions() {                             # <ouvertes> <date|null> <places|null> <manual|auto>
  appel_admin -o /dev/null -X PUT $INS -H "$CT" \
    -d "{\"open\":$1,\"closes_at\":$2,\"max_accounts\":$3,\"approval_mode\":\"$4\"}"; }
attente() { curl -s -w ' %{http_code}\n' $API/v1/public/waitlist -H "$CT" -d "$1"; }
agir() { appel_admin -X POST $API/v1/admin/accounts/$TEST_ID/$1; }
A1=essai-1-$RANDOM@example.com; A2=essai-2-$RANDOM@example.com
```

## 1. Inscriptions fermées ou complètes

```bash
curl -s -o /dev/null -w '%{http_code}\n' $API/v1/me     # CPT-01 : 401
inscriptions false null null manual          # 200
curl -s $API/v1/public/registration; echo    # CPT-15 : open false, closed, sans nombre de places
appel $API/v1/me                             # CPT-09 : 403 registration_closed
inscriptions true '"2026-01-01T00:00:00Z"' null manual
curl -s $API/v1/public/registration; echo    # CPT-12 : date passée, closed
PLACES=$(curl -s -H "Authorization: Bearer $ADMIN_TOKEN" $INS | _json occupied)
inscriptions true null $PLACES manual
curl -s $API/v1/public/registration; echo    # CPT-13 : full
appel $API/v1/me                             # CPT-13 : 403 registration_full
```

## 2. Liste d'attente

```bash
attente "{\"email\":\" ${A1^^} \",\"consent\":true}"    # CPT-17 : 202 accepted
attente "{\"email\":\"$A1\",\"consent\":true}"         # CPT-18 : même réponse
attente "{\"email\":\"$A1\",\"consent\":false}" | tail -c 4   # CPT-17 : 422
attente "{\"email\":\"$A2\",\"consent\":true}"         # 202
appel_admin -X DELETE $API/v1/admin/waitlist/$A2        # CPT-20 : 204
appel_admin -X DELETE $API/v1/admin/waitlist/$A2        # CPT-20 : 404 not_found
appel_admin -X POST $API/v1/admin/waitlist/notify       # CPT-19 : 409 registration_full
inscriptions true null null manual
attente "{\"email\":\"$A1\",\"consent\":true}"         # CPT-17 : 409 registration_open
appel_admin -X POST $API/v1/admin/waitlist/notify       # CPT-19 : 202, queued 1 ou plus
sleep 2; mails                               # CPT-19 : « Les inscriptions … sont ouvertes » à essai-1
sql "SELECT count(*) FROM cardioanalysis.waitlist WHERE email='$A1'"   # CPT-19 : 0
```

## 3. Demande en attente, puis acceptée

```bash
jeton
appel $API/v1/me                             # CPT-06, 07, 08, 09 : 200, pending, nom « Essai »
appel -X PATCH $API/v1/me -H "$CT" -d '{"display_name":"Nouveau"}'     # CPT-03 : 403 account_pending
agir suspend                                 # CPT-22 : 409 invalid_transition
agir approve                                 # CPT-22 : 200, approved
appel -X PATCH $API/v1/me -H "$CT" -d '{"display_name":"Nouveau"}'     # CPT-02, 04 : 200, même jeton
appel -o /dev/null -X PATCH $API/v1/me -H "$CT" -d '{"display_name":""}'   # CPT-04 : 422
appel $API/v1/admin/accounts                 # CPT-21 : 403 admin_only
sleep 2; mails                               # CPT-28 : « … est ouvert » à la personne, « Nouvelle demande … » à l'administrateur
```

## 4. Suspension et administration

```bash
agir suspend                                 # CPT-24 : 200, sessions_revoked true
appel $API/v1/me                             # CPT-03 : 200, suspended, profile null
appel -X PATCH $API/v1/me -H "$CT" -d '{"display_name":"Encore"}'      # CPT-02 : 403 account_suspended
agir reactivate                              # CPT-22 : 200, approved
appel_admin -X POST $API/v1/admin/accounts/$ADMIN_ID/suspend           # CPT-23 : 409 own_account
appel_admin -X DELETE $API/v1/admin/accounts/$ADMIN_ID                 # CPT-23 : 409 own_account
uv run python -m app.accounts set-role "$TEST_ID" admin > /dev/null
agir suspend                                 # CPT-31 : 409 admin_account, toujours approved
appel_admin -X DELETE $API/v1/admin/accounts/$TEST_ID                  # CPT-31 : 409 admin_account, rien d'effacé
uv run python -m app.accounts set-role "$TEST_ID" user > /dev/null
appel_admin "$API/v1/admin/accounts?q=${TEST_ID:0:8}"   # CPT-26 : un compte, sans adresse e-mail
appel_admin "$API/v1/admin/audit?limit=20" | grep -o '"action":"[a-z_.]*"' | sort | uniq -c   # CPT-27 : account.*, registration.update, waitlist.*
appel_admin "$API/v1/admin/audit?limit=20" | grep -c '@'               # CPT-27 : 0
```

## 5. Refus et validation automatique

```bash
compte_supprimer                             # 204, puis 0 compte restant
identite_creer; appel -o /dev/null $API/v1/me           # 200
agir reject                                  # CPT-22 : 200, rejected
appel $API/v1/me                             # CPT-03 : 200, rejected, profile null
compte_supprimer                             # CPT-03 : 204
inscriptions true null null auto
identite_creer; appel $API/v1/me             # CPT-08 : 200, approved
sleep 2; mails                               # CPT-28 : « Votre demande d'accès … », « … est ouvert », « Nouveau compte bêta ouvert … »
for _ in $(seq 35); do curl -s -o /dev/null -w '%{http_code}\n' $API/v1/public/registration; done | sort | uniq -c   # CPT-16 : des 200, puis des 429
```

## Nettoyer et arrêter

```bash
reglage_remettre registration                # UPDATE 1
compte_supprimer; admin_supprimer            # 204 et 0 compte restant, deux fois
sql "DELETE FROM cardioanalysis.waitlist WHERE email IN ('$A1', '$A2')"
mails_vider; api_stop; stack_stop            # 0 service encore démarré
```

## Dernier passage

| Date | Version | Résultat |
|---|---|---|
| 2026-12-20 | 0.4.0 en cours | tout conforme |
