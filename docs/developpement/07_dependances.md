# 07 — Dépendances

[uv](https://docs.astral.sh/uv/) gère Python, l'environnement et les paquets. Sa version est
fixée à trois endroits : le poste, `UV_VERSION` dans `.gitlab-ci.yml` et `ARG UV_VERSION` dans
`build/Dockerfile`. Les changer **en même temps** : `tests/test_build.py` échoue si les deux
derniers diffèrent.

| Fichier | Rôle | Versionné |
|---|---|---|
| `pyproject.toml` | Dépendances déclarées ; outils de développement dans le groupe `dev` | oui |
| `uv.lock` | Versions exactes, jamais modifié à la main | oui |
| `.python-version` | Version de Python | oui |
| `.venv/` | Environnement local | non |

| Je veux… | Commande |
|---|---|
| Installer ou mettre à jour `.venv` | `uv sync` |
| Ajouter une dépendance | `uv add <paquet>` |
| Ajouter un outil de développement | `uv add --dev <paquet>` |
| Retirer une dépendance | `uv remove <paquet>` |
| Mettre à jour un paquet | `uv lock --upgrade-package <paquet> && uv sync` |
| Tout mettre à jour | `uv lock --upgrade && uv sync` |
| Vérifier `uv.lock`, comme la pipeline | `uv lock --check` |

- Committer `uv.lock` avec `pyproject.toml`.
- Jamais de `pip install` dans `.venv`.
- Mettre à jour cardiolab demande plus de vérifications :
  [page 04](04_base-et-migrations.md#mettre-à-jour-cardiolab).
