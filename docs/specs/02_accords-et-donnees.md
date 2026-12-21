# 02 — Accords et données personnelles

> Version : 0.3.0, complétée en 0.4.0 (ACC-08, ACC-16, ACC-17). Tests manuels : [02](../tests-manuels/02_accords-et-donnees.md).

## Besoin

Le service traite des données de santé. La personne doit donner des accords clairs, pouvoir
les relire et les retirer. Elle doit aussi pouvoir tout effacer, seule et à tout moment.

## Parcours

1. À l'inscription, le site présente les documents et enregistre chaque réponse.
2. Dans son profil, la personne relit ses accords et change ceux qui sont facultatifs.
3. Si un document change, le site le présente à nouveau.
4. Pour quitter le service, elle supprime son compte.

## Documents

| Document | Objet | Obligatoire |
|---|---|---|
| `age_18` | Avoir 18 ans ou plus | oui |
| `terms` | Conditions d'utilisation | oui |
| `health_data` | Traitement des données de santé | oui |
| `contact` | Être contacté au sujet de la bêta | non |
| `newsletter` | Recevoir les nouvelles | non |

## Règles

### Accords

| Règle | Description | Vérifiée par |
|---|---|---|
| **ACC-01** | Chaque réponse est ajoutée à l'historique avec la version du document et la date du serveur. Une réponse enregistrée n'est jamais modifiée. | auto, manuel |
| **ACC-02** | On ne peut répondre qu'à la version en vigueur d'un document. | auto, manuel |
| **ACC-03** | Quand un document change, l'ancienne réponse est signalée comme dépassée. Accepter la nouvelle version est noté comme un nouvel accord. | auto, manuel |
| **ACC-04** | Un accord facultatif se retire à tout moment. | auto, manuel |
| **ACC-05** | Un accord obligatoire ne se retire pas seul : il faut supprimer son compte. | auto, manuel |
| **ACC-06** | Répéter la même réponse n'ajoute rien. | auto, manuel |
| **ACC-07** | Tous les comptes peuvent relire leurs accords. Seuls les comptes en attente ou approuvés peuvent les changer. | auto |
| **ACC-08** | Aucune donnée de santé n'est enregistrée sans les trois accords obligatoires. Un accord donné à une version précédente reste suffisant. | auto, manuel |

### Suppression du compte

| Règle | Description | Vérifiée par |
|---|---|---|
| **ACC-09** | Chacun peut supprimer son compte, quel que soit son statut. Un administrateur peut aussi supprimer celui d'un autre. | auto, manuel |
| **ACC-10** | La suppression efface les données de santé, le profil, le compte, les accords, le questionnaire, les exceptions et l'utilisateur Keycloak. Elle est immédiate et définitive. | auto, manuel |
| **ACC-11** | Si Keycloak ne répond pas, les données sont déjà effacées et la demande peut être répétée pour finir. | auto |
| **ACC-12** | Répéter la suppression est sans effet. | auto, manuel |
| **ACC-13** | Le dernier administrateur approuvé ne peut pas être supprimé. | auto |
| **ACC-14** | Le journal garde la date, l'identifiant technique du compte, l'auteur et le nombre de lignes effacées. Il ne contient ni nom, ni e-mail, ni donnée de santé. | auto, manuel |
| **ACC-15** | Si la suppression chez Keycloak n'est pas configurée, rien n'est effacé. | auto |

### Journaux techniques

| Règle | Description | Vérifiée par |
|---|---|---|
| **ACC-16** | Le serveur note chaque requête avec son heure, sa méthode, sa route et son statut. Il ne note ni l'adresse IP, ni les valeurs de l'adresse : identifiant, date d'une mesure ou filtre. Par exemple `DELETE /v1/measurements/{protocol}/{day}`. | auto, manuel |
| **ACC-17** | Les actions d'un sportif sur ses propres données, comme un import ou une suppression, ne sont pas inscrites au journal d'administration : leur suite formerait son historique de mesures. | auto, manuel |

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Version qui n'est pas en vigueur | 422 | `consent_version_mismatch` | ACC-02 |
| Retrait d'un accord obligatoire | 409 | `use_account_deletion` | ACC-05 |
| Compte refusé ou suspendu | 403 | `account_rejected`, `account_suspended` | ACC-07 |
| Accord obligatoire manquant pour enregistrer : `consent_type` indique le premier | 403 | `consent_required` | ACC-08 |
| Suppression du dernier administrateur | 409 | `last_admin` | ACC-13 |
| Données effacées, mais pas l'utilisateur Keycloak | 502 | `auth_deletion_failed` | ACC-11 |
| Suppression non configurée | 503 | `auth_admin_unavailable` | ACC-15 |
| Versions des documents non configurées | 503 | `consent_versions_unavailable` | ACC-02 |

## Hors périmètre

- Textes des documents : ils sont sur le site.
- Vérifier l'âge réel : la personne déclare avoir 18 ans ou plus.
- Exporter ses données : à venir.
- Copies de sauvegarde de la base : une donnée effacée y reste jusqu'à leur expiration.
