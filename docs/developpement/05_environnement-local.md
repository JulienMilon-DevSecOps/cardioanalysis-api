# 05 — Environnement local

## Premier lancement, sans base

Cela suffit pour lancer l'API et les tests unitaires. Il faut seulement
[uv](https://docs.astral.sh/uv/), qui installe Python au besoin.

```bash
uv sync
cp .env.example .env
uv run pytest -m "not integration and not keycloak"  # tests unitaires
uv run uvicorn app.main:app --reload --port 8001     # Ctrl+C pour arrêter
```

`http://localhost:8001/health` répond, et `/docs` aussi si `API_DOCS_ENABLED=true` est dans `.env` (c'est le cas de `.env.example` ; la valeur par défaut est `false`). Les autres routes demandent une base et
Keycloak.

## Avec une base et Keycloak

1. Préparer votre stack locale et `IDENTITY_DIR` : voir
   [les tests manuels](../tests-manuels/00_preparation.md#votre-stack-locale).
2. Remplir `.env` avec les valeurs de votre stack.
3. Démarrer la stack, puis appliquer les migrations de cardiolab et de l'API
   ([page 04](04_base-et-migrations.md)).

```bash
source docs/tests-manuels/fonctions.sh
stack_start
uv run python -c "from app.services.db import get_repository
with get_repository() as repo: print(repo.run_migrations() or 'cardiolab : à jour')"
uv run python -m app.migrate
stack_stop
```

4. Créer votre administrateur : voir
   [First administrator](../../README.md#first-administrator).

## Démarrer seulement le nécessaire

La stack reste **arrêtée par défaut**.

| Usage | Services | Démarrage |
|---|---|---|
| `uv run pytest` | PostgreSQL | Automatique, puis arrêt |
| `uv run pytest -m keycloak` | PostgreSQL et Keycloak | Automatique, puis arrêt |
| Migrations | PostgreSQL | À la main |
| Appeler l'API | PostgreSQL, Keycloak et Mailpit | À la main |

pytest n'arrête que ce qu'il a démarré.

## Fichiers `.env`

Toutes les variables sont décrites dans le [README](../../README.md#configuration). À savoir :

- `ENV_FILE` choisit le fichier chargé : `ENV_FILE=.env.autre uv run uvicorn app.main:app`.
- Les variables `DB_*_TEST` visent **toujours une base locale**, dans tous les fichiers.
- `config.py` est le seul module qui lit l'environnement. Une nouvelle variable s'ajoute dans
  `config.py`, `.env.example` et le README.
- Aucun fichier `.env` n'est versionné.
- Ne jamais charger un `.env` dans le terminal avec `set -a; . .env` : ses variables passeraient
  avant celles de tout `docker compose` lancé ensuite.
