# 01 — Architecture

L'arborescence complète et le schéma des couches sont dans le
[README](../../README.md#architecture).

## Le trajet d'une requête

1. Le client envoie un jeton d'accès Keycloak : `Authorization: Bearer <jeton>`.
2. `auth/` vérifie le jeton.
3. `dependencies.py` lit le compte en base, puis contrôle le statut, le rôle, la
   fonctionnalité et les accords.
4. `routers/` valide l'entrée, appelle un service et traduit ses erreurs en HTTP.
5. `services/` applique les règles et accède à la base, à cardiolab et à Keycloak.

Aucune couche ne saute un niveau : un router n'écrit jamais de SQL, un service ne connaît pas
HTTP.

## Rôle de chaque couche

| Couche | Fait | Ne doit pas |
|---|---|---|
| `routers/` | Déclarer la route et ses dépendances, appeler le service, traduire ses exceptions en `HTTPException` avec un `detail.code` | Écrire du SQL, importer cardiolab, contenir une règle métier |
| `schemas/` | Types Pydantic d'entrée et de sortie, contraintes des champs | Contenir de la logique, accéder à la base, importer cardiolab |
| `services/` | Règles métier en fonctions pures, repositories SQL (la connexion est fournie), appels à cardiolab et à Keycloak | Manipuler `Request` ou `HTTPException`, lire l'environnement |
| `dependencies.py` | Passer du jeton au compte, puis aux droits ; fournir la connexion et les repositories | Contenir du SQL |
| `auth/` | Vérifier le jeton et produire `CurrentUser` | Accéder à la base, importer cardiolab |
| `config.py` | Lire l'environnement une fois et exposer des constantes | — (`os.getenv` est interdit ailleurs) |
| `migrations/` | Créer et faire évoluer les tables de l'API | Être modifiée une fois appliquée |
| `cors.py` | Lire et vérifier les sites autorisés | Autoriser `*` ou les cookies |
| `main.py` | Créer l'application et brancher les routers | Contenir de la logique métier |

Dans `main.py`, `allow_origins` reste la **dernière** ligne : CORS doit envelopper les autres
middlewares.

## Règles d'import

- cardiolab est importé **uniquement dans `services/`**.
- `routers/` peut importer `schemas/`, `services/` et `dependencies.py`.
- `services/` n'importe jamais `routers/` ni `dependencies.py`.
