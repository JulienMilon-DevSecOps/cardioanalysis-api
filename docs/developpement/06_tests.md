# 06 — Tests

Les familles de tests et leurs commandes principales sont dans le
[README](../../README.md#tests). Les tests manuels sont [à part](../README.md#tests-manuels).

## Commandes utiles

```bash
uv run pytest tests/test_features.py -v    # un fichier
uv run pytest -k "locked"                  # les tests dont le nom contient « locked »
uv run pytest -x --lf                      # relancer les échecs, s'arrêter au premier
```

La couverture minimale est de 80 % sur `app/`. Elle se mesure avec les tests d'intégration :
eux seuls couvrent le SQL.

## Écrire un test

| Famille | Comment |
|---|---|
| Unitaire | Remplacer un repository par son faux : `app.dependency_overrides[get_xxx] = lambda: fake`. Les faux de `tests/fakes.py` appliquent les vraies règles. Les jetons de `tests/tokens.py` passent la vraie vérification |
| Intégration | Créer des tables `_cardioanalysis_test_*` à partir des vraies migrations, puis les supprimer. Les vraies tables ne sont jamais touchées |
| Keycloak | Créer des utilisateurs jetables en `@example.com`, puis les supprimer |

- Chaque règle d'une spec a un test, automatique ou manuel.
- Les enregistrements sont générés dans le test ou viennent des exemples publics de cardiolab,
  jamais d'un fichier privé.

## Vérifier CORS à la main

Sans base ni Keycloak. Le `.env` n'est pas modifié.

```bash
CORS_ALLOWED_ORIGINS="http://localhost:5173" uv run uvicorn app.main:app --port 8001 > /tmp/api.log 2>&1 &
sleep 4
demande() { curl -s -i -X OPTIONS http://localhost:8001/v1/me -H "Origin: $1" \
  -H "Access-Control-Request-Method: GET" | grep -iE '^HTTP|allow-origin'; }
demande http://localhost:5173              # 200 et access-control-allow-origin
demande https://autre.example.com          # 400, sans allow-origin
kill %1
CORS_ALLOWED_ORIGINS="*" uv run python -c "import app.main" 2>&1 | tail -1   # ValueError
```

## En intégration continue

La pipeline lance Ruff, les migrations et les tests sur un PostgreSQL jetable, puis contrôle
les dépendances et l'image. Les tests `keycloak` n'y sont pas : les lancer avant de pousser un
changement d'authentification.

## Avant de pousser

```bash
uv run ruff check . && uv run ruff format --check .
uv lock --check
uv run pytest
uv run pytest -m keycloak                  # si l'authentification a changé
git status --short                         # aucun .env ni fichier privé
```
