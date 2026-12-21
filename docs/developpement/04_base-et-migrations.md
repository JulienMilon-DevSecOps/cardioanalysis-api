# 04 — Base et migrations

La liste des tables et les commandes sont dans le
[README](../../README.md#database-and-migrations).

## Organisation

Une base, un schéma `cardioanalysis`, et un rôle applicatif propriétaire qui ne voit que ce
schéma. Deux séries de migrations y cohabitent :

| Série | Tables | Suivi |
|---|---|---|
| `A<nnn>`, dans `app/migrations/` | Comptes, accords, fonctionnalités, réglages | `api_schema_migrations` |
| `V<nnn>`, livrées par cardiolab | Données de santé | `schema_migrations` |

Les lignes liées à un compte sont supprimées avec lui (`ON DELETE CASCADE`). Les données de
cardiolab le sont par `delete_user_data`.

## Écrire une migration

Les règles complètes sont dans [app/migrations/README.md](../../app/migrations/README.md).
L'essentiel :

- une table change **seulement** par une migration, jamais à la main ni au démarrage ;
- une migration appliquée **ne se modifie jamais** : en écrire une nouvelle ;
- une migration = une transaction ;
- les données de départ sont insérées par la migration qui crée la table.

## Après un merge

```bash
uv run python -m app.migrate --status     # ce qui reste à appliquer, sans rien changer
uv run python -m app.migrate
```

PostgreSQL doit être démarré. Une migration en erreur est annulée, et la base reste inchangée.
Sur un environnement réel : sauvegarder d'abord, puis migrer **avant** de déployer la nouvelle
image.

## Mettre à jour cardiolab

1. Lire son CHANGELOG entre les deux versions : migrations et changements de calcul.
2. Relever `cardiolab>=X.Y.Z` dans `pyproject.toml`, puis :

   ```bash
   uv lock --upgrade-package cardiolab && uv sync
   uv run pytest
   uv run pytest -m keycloak
   ```

3. Voir les migrations de cardiolab en attente, sans rien changer :

   ```bash
   uv run python -c "
   from app.services.db import get_connection
   from cardiolab.database.migrator import MIGRATIONS_DIR
   cur = get_connection().cursor()
   cur.execute('SELECT version FROM schema_migrations')
   done = {v for (v,) in cur.fetchall()}
   print(sorted(f.stem for f in MIGRATIONS_DIR.glob('V*.sql') if f.stem not in done) or 'aucune')"
   ```

4. Les appliquer avec la commande du [README](../../README.md#database-and-migrations).
5. Si le CHANGELOG de cardiolab demande un recalcul (un protocole calculé autrement, comme le
   test orthostatique en 0.13.0), recalculer les séances enregistrées, API arrêtée, avec la
   commande du README : d'abord `dry_run=True`, en local, puis sur l'environnement concerné.
6. Rejouer les pages de [tests manuels](../tests-manuels/00_preparation.md) touchées par le
   changement, et noter le passage en bas de chaque page.

`tests/test_health_data_integration.py` vérifie que supprimer un compte vide toutes les tables
utilisateur de la nouvelle version.
