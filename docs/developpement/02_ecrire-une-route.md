# 02 — Écrire une route

## Étapes, dans l'ordre

1. **Spec** : écrire ou modifier les règles dans [docs/specs/](../README.md#spécifications-fonctionnelles)
   et les faire valider. Décider aussi des tables, des routes et des codes d'erreur.
2. **Migration**, si une table change ([page 04](04_base-et-migrations.md)).
3. **Service** : la règle en fonction pure, puis le repository SQL.
4. **Schemas** d'entrée et de sortie.
5. **Router** : dépendances, appel du service, traduction des erreurs. Le brancher dans
   `routers/__init__.py` et `main.py`.
6. **Vérifier** avec `uv run ruff check .`, la page `/docs` et `curl`.
7. **Docstrings** en anglais, puis **tests** ([page 06](06_tests.md)).
8. **Documentation** : colonne « Vérifiée par » de la spec, page de tests manuels, README et
   CHANGELOG.

## Squelette

```python
# app/routers/widgets.py
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies import get_widgets, require_feature
from app.schemas.widgets import WidgetRequest, WidgetResponse
from app.services.accounts import Account
from app.services.widgets import WidgetLimitError, WidgetRepository

router = APIRouter(prefix="/widgets", tags=["widgets"])  # /v1 is added by main.py


@router.post("")
def create_widget(
    body: WidgetRequest,
    account: Annotated[Account, Depends(require_feature("widgets"))],
    widgets: Annotated[WidgetRepository, Depends(get_widgets)],
) -> WidgetResponse:
    """Create a widget for the authenticated user."""
    try:
        widget = widgets.create(account.user_id, body.name)
    except WidgetLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "widget_limit", "message": "Too many widgets"},
        ) from exc
    return WidgetResponse(id=widget.id, name=widget.name)
```

- **`def`, pas `async def`**, pour une route qui touche la base ou calcule : psycopg2 est
  bloquant, et FastAPI exécute les `def` dans d'autres threads.
- **L'utilisateur vient toujours du jeton** (`account.user_id`), jamais du chemin ni de la
  requête. Seules les routes `/v1/admin/…` reçoivent un identifiant de compte.
- Chaque repository a sa dépendance `get_<nom>` dans `dependencies.py` : les tests peuvent
  ainsi le remplacer.

## Choisir les dépendances

| Route | Dépendance | Refus |
|---|---|---|
| Ouverte à tout compte | `get_account` | 403 `account_missing` |
| Réservée à certains statuts | `require_status(…)` | 403 `account_<statut>` |
| Route métier | `require_feature("<clé>")` | 403 `feature_disabled` |
| **Enregistrer une donnée de santé** | `require_agreements`, en plus de `require_feature` | 403 `consent_required` |
| Administration | `require_admin` | 403 `admin_only` |
| Publique, sans jeton | `public_rate_limit`, sur le router | 429 `rate_limited` |
| Supprimer son compte | `valid_user_id` : un jeton valide suffit | 403 `account_missing` |

Deux tests de `tests/test_features.py` surveillent ces choix :

- l'administration et les droits RGPD ne dépendent **jamais** d'une fonctionnalité ;
- une route qui modifie des données exige les accords, ou figure dans la liste des exceptions.

Une nouvelle fonctionnalité est ajoutée par une migration, à l'état `off`.

## Erreurs

Toute erreur métier a la forme `{"detail": {"code": "…", "message": "…"}}`. Le site décide
d'après `code`. Le message est en anglais et sert au diagnostic. La liste des codes est dans le
[README](../../README.md#errors) : la compléter pour chaque nouveau code.

## Conventions

| Sujet | Règle |
|---|---|
| Transaction | Une méthode d'écriture fait `commit` à la fin, ou `rollback` puis `raise` en cas d'erreur. Le journal s'écrit dans la même transaction |
| Concurrence | Lire puis écrire la même ligne : `SELECT … FOR UPDATE` |
| Données de santé | `with user_lock(conn, user_id), get_repository() as repo:`, dans cet ordre. Après un ajout, un remplacement ou une suppression : `rescore(repo, user_id, protocole, since=jour)` |
| SQL | Valeurs en paramètres (`%s`), noms de tables avec `psycopg2.sql.Identifier`. Jamais de f-string |
| Journaux | Ni identifiant, ni e-mail, ni jeton, ni secret, ni donnée de santé |
| Administration | Aucune donnée de santé dans les réponses ni dans le journal |
| Noms des schemas | `…Request`, `…Response`, `…Record` pour un élément de liste |
| Docstrings | Anglais, style Google, contrôlées par Ruff |
| Langues | Code, docstrings, README et CHANGELOG en anglais ; issues, commits et `docs/` en français |

## Recevoir un fichier

Modèle : `routers/imports.py` et `services/imports.py`.

| Sujet | Règle |
|---|---|
| Taille | `route_class=LimitedUploadRoute` sur le router **et** `check_file_size(file)` au début de la route. FastAPI lit tout le formulaire avant les dépendances : un contrôle dans la route seule arrive trop tard |
| Nombre de lignes | Refuser au-delà de `MAX_LINES` **avant** d'appeler cardiolab |
| Durée de l'analyse | La mémoire peut croître avec le carré du nombre de battements. Pour un nouveau protocole, mesurer d'abord, puis fixer sa limite. Une seule analyse à la fois (`_analysis_slot`) |
| Fichier temporaire | `with tempfile.NamedTemporaryFile()` : il est effacé même en cas d'erreur |
| Nom du fichier | Jamais journalisé, enregistré ni renvoyé. Ne pas recopier les messages d'erreur de cardiolab, qui le citent |
| Format | cardiolab le reconnaît d'après le contenu. Nouveau format : compléter `SUPPORTED_FORMATS` et `RecordingFormat` |
| Qualité | La calculer après correction : cardiolab note le signal brut « poor » dès un battement anormal |
