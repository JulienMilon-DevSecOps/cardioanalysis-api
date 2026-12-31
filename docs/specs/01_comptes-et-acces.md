# 01 — Comptes et accès

> Version : 0.3.0, complétée en 0.5.0 (CPT-31). Tests manuels : [01](../tests-manuels/01_comptes-et-acces.md).

## Besoin

La bêta s'ouvre par périodes, avec un nombre de places limité. L'administrateur choisit qui
entre. Une personne qui arrive trop tard peut laisser son adresse pour être prévenue.

## Parcours

1. La personne s'inscrit sur la page de Keycloak, confirme son adresse et choisit son mot de
   passe.
2. À sa première visite, l'API crée son compte **en attente**.
3. L'administrateur reçoit un e-mail, puis accepte ou refuse la demande.
4. La personne reçoit la réponse par e-mail. Si elle est acceptée, elle utilise le service.

Si les inscriptions sont fermées ou complètes, le site propose la **liste d'attente**.

## Statuts d'un compte

| Statut | Ce que la personne peut faire |
|---|---|
| `pending`, en attente | Voir son compte, gérer ses accords, répondre au questionnaire, supprimer son compte |
| `approved`, approuvé | Utiliser le service |
| `rejected`, refusé | Voir son statut, relire ses accords, supprimer son compte |
| `suspended`, suspendu | Comme un compte refusé |

```
en attente ──accepter──► approuvé ──suspendre──► suspendu
     │                      ▲                       │
     └──refuser──► refusé   └───────réactiver───────┘
```

## Règles

### Accès

| Règle | Description | Vérifiée par |
|---|---|---|
| **CPT-01** | Un jeton Keycloak valide est obligatoire, sauf pour l'état de l'API et les routes publiques. | auto, manuel |
| **CPT-02** | Le statut et le rôle sont lus à chaque demande : un changement s'applique tout de suite. | auto, manuel |
| **CPT-03** | Chaque statut donne les droits du tableau ci-dessus, et aucun autre. | auto, manuel |
| **CPT-04** | Une personne approuvée peut changer son nom affiché, de 1 à 50 caractères visibles : les caractères de contrôle, invisibles ou d'inversion du sens d'écriture sont refusés. L'adresse et le mot de passe se changent dans Keycloak. | auto, manuel |
| **CPT-05** | Les écrans de bienvenue sont marqués comme vus une fois, pour tous les appareils. | auto |

### Création du compte

| Règle | Description | Vérifiée par |
|---|---|---|
| **CPT-06** | Le compte est créé à la première visite, si les inscriptions sont ouvertes et si l'utilisateur Keycloak existe, est actif et a confirmé son adresse. | auto, manuel |
| **CPT-07** | Le nom affiché est d'abord le prénom ou pseudo saisi à l'inscription, sinon « Utilisateur ». | auto, manuel |
| **CPT-08** | Le compte est créé en attente. Si l'administrateur a choisi la validation automatique, il est créé approuvé. | auto, manuel |
| **CPT-09** | Un refus ne crée rien et garde l'utilisateur Keycloak : son compte sera créé à sa prochaine visite, une fois les inscriptions rouvertes. | auto, manuel |
| **CPT-10** | Un compte supprimé n'est pas recréé par un jeton encore valide. | auto |

### Périodes d'inscription

| Règle | Description | Vérifiée par |
|---|---|---|
| **CPT-11** | Les inscriptions sont fermées tant qu'un administrateur ne les ouvre pas. | auto |
| **CPT-12** | Elles sont fermées si l'interrupteur est coupé ou si la date de fermeture est passée. Un réglage illisible vaut fermé. | auto, manuel |
| **CPT-13** | Elles sont complètes quand le nombre de places est atteint. Tous les comptes occupent une place, sauf les refusés. Deux personnes ne peuvent pas prendre la dernière place. | auto, manuel |
| **CPT-14** | Fermer les inscriptions ne change rien pour les comptes existants. | auto |
| **CPT-15** | Le site peut savoir si elles sont ouvertes, pourquoi elles ne le sont pas et quand elles ferment. Il ne connaît jamais le nombre de places. | auto, manuel |
| **CPT-16** | Les routes publiques acceptent 30 appels par minute et par adresse IP, par défaut. | auto, manuel |

### Liste d'attente

| Règle | Description | Vérifiée par |
|---|---|---|
| **CPT-17** | On s'y inscrit seulement quand les inscriptions sont fermées ou complètes, en donnant son accord. | auto, manuel |
| **CPT-18** | La réponse est la même pour une adresse nouvelle ou déjà connue : personne ne peut savoir qui est inscrit. | auto, manuel |
| **CPT-19** | L'administrateur prévient la liste quand les inscriptions sont ouvertes. Chaque adresse est effacée dès que son e-mail est parti. En cas d'échec, elle reste pour la fois suivante. | auto, manuel |
| **CPT-20** | Une adresse jamais prévenue est effacée après 365 jours, par défaut. L'administrateur peut en effacer une sur demande. | auto, manuel |

### Administration

| Règle | Description | Vérifiée par |
|---|---|---|
| **CPT-21** | Elle est réservée aux administrateurs approuvés et ne montre aucune donnée de santé. | auto, manuel |
| **CPT-22** | Seuls les changements du schéma des statuts sont possibles. | auto, manuel |
| **CPT-23** | Un administrateur ne peut ni changer son propre statut, ni se supprimer depuis l'administration. | auto, manuel |
| **CPT-24** | Refuser ou suspendre un compte ferme aussi ses sessions Keycloak. Si Keycloak ne répond pas, le changement est conservé et l'administrateur en est averti. | auto, manuel |
| **CPT-25** | Une action groupée porte sur 1 à 100 comptes. Chacun est traité séparément : un échec n'arrête pas les autres. | auto |
| **CPT-26** | On cherche un compte par son nom, le début de son identifiant ou son statut. Son adresse e-mail n'est pas affichée. | auto, manuel |
| **CPT-27** | Chaque changement est inscrit au journal, avec son auteur et sa date. Le journal ne contient aucune adresse e-mail. | auto, manuel |
| **CPT-31** | Depuis l'administration, aucun changement de statut ni aucune suppression n'est possible sur un compte administrateur, quel que soit son statut. Son rôle doit d'abord être retiré en ligne de commande (`set-role`). Un administrateur peut toujours supprimer son propre compte, sauf le dernier. | auto, manuel |

### E-mails

| Règle | Description | Vérifiée par |
|---|---|---|
| **CPT-28** | La personne est prévenue quand son compte est accepté ou refusé. L'administrateur est prévenu de chaque nouveau compte. | auto, manuel |
| **CPT-29** | L'adresse est lue dans Keycloak au moment de l'envoi. L'API ne conserve que celles de la liste d'attente. | auto |
| **CPT-30** | Un e-mail qui ne part pas n'annule jamais l'action. | auto |

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Jeton absent, invalide ou expiré | 401 | — | CPT-01 |
| Statut qui ne donne pas ce droit | 403 | `account_pending`, `account_rejected`, `account_suspended` | CPT-03 |
| Utilisateur Keycloak supprimé ou désactivé | 403 | `account_missing` | CPT-06, CPT-10 |
| Adresse non confirmée | 403 | `email_not_verified` | CPT-06 |
| Première visite, inscriptions fermées ou complètes | 403 | `registration_closed`, `registration_full` | CPT-09 |
| Pas administrateur | 403 | `admin_only` | CPT-21 |
| Compte inconnu | 404 | `account_not_found` | CPT-22 |
| Adresse absente de la liste d'attente | 404 | `not_found` | CPT-20 |
| Changement de statut impossible | 409 | `invalid_transition` | CPT-22 |
| Action sur son propre compte | 409 | `own_account` | CPT-23 |
| Action sur un autre compte administrateur | 409 | `admin_account` | CPT-31 |
| Liste d'attente alors que les inscriptions sont ouvertes | 409 | `registration_open` | CPT-17 |
| Prévenir la liste alors qu'elles sont fermées ou complètes | 409 | `registration_closed`, `registration_full` | CPT-19 |
| Champ invalide | 422 | — | CPT-04, CPT-17 |
| Trop d'appels publics | 429 | `rate_limited` | CPT-16 |
| Keycloak injoignable ou non configuré | 503 | `auth_unavailable`, `auth_admin_unavailable` | CPT-01, CPT-06 |
| Envoi d'e-mails non configuré | 503 | `mailer_unavailable` | CPT-19 |

## Hors périmètre

- Page d'inscription, confirmation de l'adresse, mot de passe oublié : gérés par Keycloak.
- Ouvrir le lien « S'inscrire » de Keycloak : à la main, en même temps que CPT-11.
- Supprimer un compte : [spec 02](02_accords-et-donnees.md).
