# 08 — Workflow

## Cycle d'une issue

1. Créer une branche par issue, depuis `develop`.
2. Écrire ou modifier la spec et la faire valider.
3. Coder, puis écrire docstrings et tests, puis la documentation.
4. Ouvrir une merge request vers `develop`.
5. Après le merge, appliquer les migrations.

Seuls les commits `chore release` vont directement sur `develop`.

## Commits

- En français, avec le numéro de l'issue : `Import : enregistrer une mesure au repos (#7)`.
- Séparés : code, tests, documentation.

## Version

1. Mettre à jour la version dans `pyproject.toml` et `uv.lock`, et la date dans le CHANGELOG.
2. Merger `develop` dans `main`.
3. Créer le tag `V-x.y.z`, identique à la version de `pyproject.toml`, puis la release.

Les versions suivent [Semantic Versioning](https://semver.org/).

## Le dépôt est public

Aucun fichier versionné ne contient :

- un secret ou un fichier `.env` ;
- une adresse IP ou un détail d'infrastructure ;
- un nom d'utilisateur, une adresse e-mail ou un identifiant réel ;
- un enregistrement privé.

Les exemples utilisent des valeurs fictives : `example.com`, `change-me`.
