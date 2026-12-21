# 03 — Authentification

Le principe et les contrôles du jeton sont dans le
[README](../../README.md#authentication-and-authorization). Cette page ajoute ce qu'il faut
savoir pour développer.

## Qui fait quoi

| Acteur | Rôle |
|---|---|
| **Keycloak** | Comptes, mots de passe, vérification de l'adresse, sessions. Il délivre les jetons |
| **L'API** | Elle ne voit jamais de mot de passe. Elle vérifie le jeton, puis lit le compte en base |
| **PostgreSQL** | Statut, rôle, accords et données. Tout est relié par l'identifiant Keycloak (`sub`) |

## Clients du realm

| Client | Type | Usage |
|---|---|---|
| `cardioanalysis-web` | Public, code + PKCE | Le site |
| `cardioanalysis-api` | Bearer-only | Audience des jetons : l'API refuse un jeton qui ne lui est pas destiné |
| `cardioanalysis-admin` | Compte de service, rôle `manage-users` seulement | L'API : lire ou supprimer un utilisateur, fermer ses sessions |
| `cardioanalysis-dev` | Public, mot de passe direct | Tests locaux seulement |

Depuis Keycloak 26.8, `cardioanalysis-admin` doit aussi avoir la portée `kc-admin-api`.

## Contenu d'un jeton d'accès

Le contenu d'un jeton est **signé, mais pas chiffré** : tout le monde peut le lire.

| Champ | Contenu | Contrôle de l'API |
|---|---|---|
| `iss` | Adresse du realm | Égale à `KEYCLOAK_ISSUER` |
| `aud` | `cardioanalysis-api` | Égale à `KEYCLOAK_AUDIENCE` |
| `sub` | Identifiant de l'utilisateur | Devient `CurrentUser.id` |
| `exp` | Date d'expiration | 401 si elle est passée, avec 10 s de tolérance |
| `typ` | `Bearer` | Refuse les jetons d'identité et de rafraîchissement |
| `email`, `given_name` | Adresse et prénom | Aucun |

Pour lire un jeton local, sans jamais le coller dans un site en ligne :

```bash
python3 -c 'import base64, json, sys; p = sys.argv[1].split(".")[1]; print(json.dumps(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))), indent=2))' "$TOKEN"
```

## À retenir

- Un jeton dure 5 minutes, même après une suspension. C'est pourquoi le statut et le rôle sont
  **relus en base à chaque requête**.
- Le rôle administrateur vient seulement de `accounts.role`, jamais du jeton. Aucune route ne
  le donne : utiliser `python -m app.accounts set-role`.
- Keycloak n'est appelé qu'à la première visite, à la suppression, à la suspension et au refus
  d'un compte, et pour envoyer un e-mail.
- Les règles du premier appel sont dans la [spec 01](../specs/01_comptes-et-acces.md#création-du-compte).
