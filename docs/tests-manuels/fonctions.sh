# Fonctions des tests manuels. À charger avec bash, depuis la racine du projet :
#   source docs/tests-manuels/fonctions.sh
# Environnement LOCAL seulement. Aucun mot de passe n'est affiché.

API=http://localhost:8001
CT="Content-Type: application/json"
JOURNAL_API=${TMPDIR:-/tmp}/cardioanalysis-api.log

# Stack locale : IDENTITY_DIR et IDENTITY_ENV_FILE, depuis l'environnement ou le .env du projet
_lire() { grep -sE "^$1=" "$2" | tail -1 | cut -d= -f2- | tr -d '"'; }
IDENTITE=${IDENTITY_DIR:-$(_lire IDENTITY_DIR .env)}
IDENTITE=${IDENTITE/#\~/$HOME}
IDENTITE_ENV=${IDENTITY_ENV_FILE:-$(_lire IDENTITY_ENV_FILE .env)}
IDENTITE_ENV=${IDENTITE_ENV:-.env}
if [ -z "$IDENTITE" ] || [ ! -f "$IDENTITE/$IDENTITE_ENV" ]; then
  echo "IDENTITY_DIR absent ou incorrect : voir docs/tests-manuels/00_preparation.md" >&2
  return 1
fi

_env() { _lire "$1" "$IDENTITE/$IDENTITE_ENV"; }
_compose() { (cd "$IDENTITE" && docker compose --env-file "$IDENTITE_ENV" "$@"); }
_json() { python3 -c 'import json, sys; print(json.load(sys.stdin).get(sys.argv[1], ""))' "$1"; }

# stack_start / stack_stop : PostgreSQL, Keycloak et Mailpit
stack_start() { _compose up -d --wait; }
stack_stop() {
  _compose stop
  echo "Services encore démarrés : $(_compose ps --services --status running | grep -c .)"
}

# api_start / api_stop : API sur le port 8001, avec le .env du projet.
# Les e-mails vont toujours dans Mailpit, quel que soit le .env : rien ne part à l'extérieur.
api_start() {
  SMTP_HOST=127.0.0.1 SMTP_PORT=1025 SMTP_SECURITY=none SMTP_USER='' SMTP_PASSWORD='' \
  SMTP_SENDER=no-reply@example.com MAIL_REPLY_TO='' MAIL_ADMIN_TO=admin@example.com \
  uv run uvicorn app.main:app --port 8001 > "$JOURNAL_API" 2>&1 &
  API_PID=$!
  for _ in $(seq 30); do curl -sf -o /dev/null $API/health && break; sleep 1; done
  curl -s $API/health; echo
}
api_stop() { [ -n "$API_PID" ] && kill "$API_PID" 2>/dev/null; wait "$API_PID" 2>/dev/null; unset API_PID; }

# appel <arguments de curl> : réponse puis statut HTTP, avec le jeton du compte de test
appel() { curl -s -w ' %{http_code}\n' -H "Authorization: Bearer $TOKEN" "$@"; }

# sql "<requête>" : base locale, en superutilisateur
sql() {
  _compose exec -T postgres psql -U "$(_env POSTGRES_USER)" -d "$(_env CARDIOANALYSIS_DB_NAME)" -Atc "$1"
}

# _jeton_admin : administrateur de Keycloak, pour créer et effacer l'utilisateur de test
_jeton_admin() {
  _env KC_BOOTSTRAP_ADMIN_PASSWORD | tr -d '\n' \
    | curl -s "$(_env KC_HOSTNAME)/realms/master/protocol/openid-connect/token" \
        -d grant_type=password -d client_id=admin-cli \
        --data-urlencode "username=$(_env KC_BOOTSTRAP_ADMIN_USERNAME)" \
        --data-urlencode "password@-" | _json access_token
}

# _jeton_de <e-mail> <mot de passe> : jeton d'un compte de test
_jeton_de() {
  printf '%s' "$2" \
    | curl -s "$(_env KC_HOSTNAME)/realms/cardioanalysis/protocol/openid-connect/token" \
        -d grant_type=password -d client_id=cardioanalysis-dev \
        --data-urlencode "username=$1" --data-urlencode "password@-" | _json access_token
}

# jeton : renouvelle TOKEN, et ADMIN_TOKEN s'il y a un administrateur (ils durent 5 minutes)
jeton() {
  TOKEN=$(_jeton_de "$TEST_EMAIL" "$TEST_PASS")
  [ -n "$ADMIN_EMAIL" ] && ADMIN_TOKEN=$(_jeton_de "$ADMIN_EMAIL" "$ADMIN_PASS")
  echo "Jeton : ${#TOKEN} caractères"
}

# identite_creer : utilisateur Keycloak jetable, sans compte ; définit TEST_ID, TEST_EMAIL et TOKEN
identite_creer() {
  TEST_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
  TEST_EMAIL="essai-$TEST_ID@example.com"
  TEST_PASS=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
  printf '%s' "$TEST_PASS" | python3 -c 'import json, sys
print(json.dumps({"ifResourceExists": "FAIL", "users": [{
    "id": sys.argv[1], "username": sys.argv[2], "email": sys.argv[2], "firstName": "Essai",
    "enabled": True, "emailVerified": True,
    "credentials": [{"type": "password", "value": sys.stdin.read(), "temporary": False}]}]}))' \
    "$TEST_ID" "$TEST_EMAIL" \
    | curl -s -o /dev/null -w 'Utilisateur Keycloak : %{http_code}\n' \
        -X POST "$(_env KC_HOSTNAME)/admin/realms/cardioanalysis/partialImport" \
        -H "Authorization: Bearer $(_jeton_admin)" -H "$CT" -d @-
  jeton
}

# compte_creer : utilisateur jetable avec un compte approuvé
compte_creer() {
  identite_creer
  uv run python -m app.accounts create "$TEST_ID" --display-name Essai --status approved
}

# compte_supprimer : efface le compte de test, ses données et son utilisateur Keycloak
compte_supprimer() {
  jeton
  appel -X DELETE $API/v1/me
  echo "Comptes restants : $(sql "SELECT count(*) FROM cardioanalysis.accounts WHERE user_id='$TEST_ID'")"
  unset TOKEN TEST_ID TEST_EMAIL TEST_PASS
}

# admin_creer / admin_supprimer : administrateur jetable, à créer avant le compte de test
admin_creer() {
  compte_creer
  uv run python -m app.accounts set-role "$TEST_ID" admin
  ADMIN_ID=$TEST_ID; ADMIN_EMAIL=$TEST_EMAIL; ADMIN_PASS=$TEST_PASS; ADMIN_TOKEN=$TOKEN
  unset TOKEN TEST_ID TEST_EMAIL TEST_PASS
}
admin_supprimer() {
  # Rôle retiré d'abord : le dernier administrateur ne peut pas être supprimé
  uv run python -m app.accounts set-role "$ADMIN_ID" user > /dev/null
  TEST_ID=$ADMIN_ID; TEST_EMAIL=$ADMIN_EMAIL; TEST_PASS=$ADMIN_PASS
  unset ADMIN_ID ADMIN_EMAIL ADMIN_PASS ADMIN_TOKEN
  compte_supprimer
}

# appel_admin <arguments de curl> : comme appel, avec le jeton de l'administrateur
appel_admin() { curl -s -w ' %{http_code}\n' -H "Authorization: Bearer $ADMIN_TOKEN" "$@"; }

# mails / mails_vider : e-mails reçus par Mailpit, du plus récent au plus ancien
mails() {
  curl -s "http://localhost:8025/api/v1/messages?limit=10" | python3 -c 'import json, sys
for m in json.load(sys.stdin)["messages"]: print(m["To"][0]["Address"], "|", m["Subject"])'
}
mails_vider() { curl -s -o /dev/null -X DELETE http://localhost:8025/api/v1/messages; }

# reglage_garder <clé> / reglage_remettre <clé> : garde un réglage, puis le remet
reglage_garder() { REGLAGE=$(sql "SELECT value FROM cardioanalysis.app_settings WHERE key='$1'"); }
reglage_remettre() {
  sql "UPDATE cardioanalysis.app_settings SET value='$REGLAGE' WHERE key='$1'"
}

# fonctionnalite <clé> true|false : ouvre ou ferme une fonctionnalité pour le compte de test
fonctionnalite() {
  sql "INSERT INTO cardioanalysis.feature_overrides (user_id, feature_key, enabled)
       VALUES ('$TEST_ID', '$1', $2)
       ON CONFLICT (user_id, feature_key) DO UPDATE SET enabled = EXCLUDED.enabled"
}

# accords_obligatoires : donne les trois accords exigés pour enregistrer une donnée de santé
accords_obligatoires() { accord age_18; accord terms; accord health_data; }

# accord <type> : donne un accord, dans sa version en vigueur
accord() {
  local version
  version=$(sql "SELECT value ->> '$1' FROM cardioanalysis.app_settings WHERE key = 'consent_versions'")
  appel -o /dev/null $API/v1/me/consents -H "$CT" \
    -d "{\"type\":\"$1\",\"granted\":true,\"version\":\"$version\"}"
}
