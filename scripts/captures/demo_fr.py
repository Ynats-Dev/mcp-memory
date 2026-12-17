"""Données fictives en français : Hélianthe Industrie, PME imaginaire (lancé par donnees_demo.py)."""
from app import regles


def remplir(s, A):
    s.ecrire("directives", """# Directives globales

Consignes valables dans toutes les conversations, quel que soit le client.

## Langue
- Répondre en français ; identifiants techniques dans leur forme d'origine.

## Changements
- Aucune intervention en production sans ticket au service desk (`SUP-…`).
- Fenêtre de maintenance : mardi 12 h 30 – 13 h 30, et jeudi soir après 19 h.
- Toute modification du pare-feu est consignée dans `infrastructure/reseau/etat`.

## Git
- Commits en français, sous l'identité de la personne ; jamais de push sans accord.
""", titre="Directives globales", auteur=A)

    s.creer_projet("infrastructure", "Infrastructure", "Réseau, serveurs et sauvegardes du siège et de l'usine")
    s.creer_projet("reseau", "Réseau", "LAN, VLAN, pare-feu et VPN", parent="infrastructure")
    s.creer_projet("serveurs", "Serveurs", "Hyperviseurs, machines virtuelles et stockage", parent="infrastructure")
    s.creer_projet("erp", "ERP & production", "ERP Odoo, ordres de fabrication et traçabilité")
    s.creer_projet("site-web", "Site web", "Site vitrine et boutique de pièces détachées")
    s.creer_projet("support", "Support", "Postes, comptes et demandes des utilisateurs")
    s.creer_projet("procedures", "Procédures", "Savoir-faire réutilisables")

    s.ecrire("infrastructure/resume", """# Infrastructure — fiche résumé

Hélianthe Industrie : 85 personnes, siège à Villeurbanne, usine à Meyzieu (VPN site à site).

| Machine | Nom / IP | Rôle |
|---|---|---|
| Pare-feu siège | `fw-siege` / `10.20.0.1` | Routage inter-VLAN, VPN |
| Hyperviseur 1 | `pve-01` / `10.20.0.11` | Proxmox VE, 14 VM |
| Serveur de fichiers | `srv-fichiers` / `10.20.0.12` | Partages SMB, quotas |
| ERP | `erp-prod` / `10.20.0.30` | Odoo 18, PostgreSQL |
| Sauvegarde | `nas-sauvegarde` / `10.20.0.40` | Sauvegardes quotidiennes, copie hors site |

**Accès** : bastion `bastion.helianthe.example`, comptes nominatifs, MFA obligatoire.
**DNS interne** : `corp.helianthe.example`, servi par les deux contrôleurs de domaine.
""", titre="Infrastructure — fiche résumé", auteur=A)

    s.ecrire("infrastructure/reseau/resume", """# Réseau — fiche résumé

| VLAN | Réseau | Usage |
|---|---|---|
| 10 | `10.20.0.0/24` | Serveurs |
| 20 | `10.20.10.0/23` | Postes du siège |
| 30 | `10.30.0.0/24` | Automates de l'usine (isolé) |
| 99 | `10.20.99.0/24` | Wi-Fi invités |

VPN site à site siège ↔ usine (IPsec), VPN nomade pour 22 utilisateurs.
""", titre="Réseau — fiche résumé", auteur=A)

    s.ecrire("infrastructure/reseau/etat", """# Réseau — état

## Pare-feu

- Règles revues en octobre ; les automates (VLAN 30) ne sortent pas sur Internet.
- Mise à jour du firmware planifiée au prochain créneau de maintenance.

## VPN

- Site à site siège ↔ usine : IPsec IKEv2, deux liens (fibre + 4G de secours).
- Nomades : client VPN déployé par GPO, authentification MFA.

## Pièges connus

- Après une bascule sur le lien 4G, l'ERP répond lentement depuis l'usine : c'est attendu.
- Le Wi-Fi invités est coupé la nuit (22 h – 6 h).
""", titre="Réseau — état", auteur=A)

    s.ecrire("infrastructure/serveurs/etat", """# Serveurs — état

## Fiche machine : pve-01

| Élément | Valeur |
|---|---|
| Modèle | Serveur 2U, 2 × 16 cœurs, 512 Go |
| Stockage | ZFS miroir, 8 × 3,84 To SSD |
| Version | Proxmox VE 9 |

## Machines virtuelles principales

- `erp-prod` — Odoo et PostgreSQL ;
- `srv-fichiers` — partages SMB ;
- `dc-01`, `dc-02` — contrôleurs de domaine ;
- `supervision` — Zabbix.

> Le serveur de fichiers `srv-fichiers` / `10.20.0.13` a été migré sur pve-01 en septembre.

## Sauvegardes

```
quotidien  21:00  VM critiques   → nas-sauvegarde
hebdo      sam.   copie complète → stockage hors site
```
""", titre="Serveurs — état", auteur=A)

    s.ecrire("infrastructure/decisions", """# Décisions — Infrastructure

## 2026-11-04 — Remplacement des switchs de l'usine

Les switchs de 2015 ne sont plus maintenus ; remplacement par des modèles administrables PoE.
Budget validé en comité.

## 2026-09-15 — Proxmox plutôt qu'un renouvellement de licences

Coût divisé par trois, compétences déjà présentes dans l'équipe.
""", titre="Journal des décisions", auteur=A)

    s.ecrire("erp/resume", """# ERP & production — fiche résumé

- **Odoo 18** sur `erp-prod`, base PostgreSQL 17 locale.
- Modules : ventes, achats, stock, fabrication (MRP), qualité.
- 48 utilisateurs ; 6 terminaux d'atelier pour la déclaration des OF.
- Prestataire : intégrateur Odoo, contrat de maintenance annuel.
""", titre="ERP & production — fiche résumé", auteur=A)
    s.ecrire("erp/tracabilite", """# Traçabilité des lots

## Principe

Chaque ordre de fabrication consomme des lots matière ; le numéro de lot est imprimé sur l'étiquette.

## Rappel produit

1. Rechercher le lot matière dans **Inventaire › Traçabilité**.
2. Exporter la liste des OF et des livraisons concernées.
3. Prévenir la qualité.
""", titre="Traçabilité des lots", auteur=A)
    s.ecrire("site-web/resume", """# Site web — fiche résumé

- Site vitrine et boutique de pièces détachées : `www.helianthe.example`.
- Hébergement mutualisé, déploiement par Git (branche `main`).
- Paiement par carte via le prestataire de paiement ; aucun numéro de carte stocké chez nous.
""", titre="Site web — fiche résumé", auteur=A)
    s.ecrire("support/resume", """# Support — fiche résumé

- Service desk : file `SUP` ; délai cible 4 h ouvrées.
- Postes : 70 portables, 15 fixes d'atelier ; inventaire dans l'outil de gestion de parc.
- Arrivées / départs : procédure `procedures/arrivee-collaborateur`.
""", titre="Support — fiche résumé", auteur=A)
    s.ecrire("support/imprimantes", """# Imprimantes

| Imprimante | IP | Emplacement |
|---|---|---|
| Copieur accueil | `10.20.10.50` | Siège, RDC |
| Étiquettes atelier | `10.30.0.60` | Usine, poste d'expédition |
""", titre="Imprimantes", auteur=A)
    s.ecrire("procedures/arrivee-collaborateur", """# Arrivée d'un collaborateur

1. Créer le compte dans l'annuaire (groupe du service).
2. Préparer le portable : image standard, chiffrement, client VPN.
3. Ouvrir l'accès ERP selon le profil demandé par le manager.
4. Remettre le matériel et faire signer la charte informatique.
""", titre="Arrivée d'un collaborateur", auteur=A)
    s.ecrire("procedures/redemarrage-erp", """# Redémarrer l'ERP

1. Prévenir l'atelier (les terminaux d'OF se déconnectent).
2. `systemctl restart odoo` sur `erp-prod`.
3. Vérifier la page de connexion et une déclaration d'OF de test.
""", titre="Redémarrer l'ERP", auteur=A)

    s.ecrire("procedures/resume", """# Procédures — fiche résumé

Savoir-faire réutilisables du service informatique : arrivées, redémarrages, rappels produit.
""", titre="Procédures — fiche résumé", auteur=A)
    s.ecrire("infrastructure/serveurs/resume", """# Serveurs — fiche résumé

Un hyperviseur Proxmox (`pve-01`), 14 VM ; sauvegarde quotidienne vers `nas-sauvegarde`.
""", titre="Serveurs — fiche résumé", auteur=A)

# Un document ancien : signalé « à revérifier »
    f = s._fichier("support/imprimantes")
    f.write_text(f.read_text().replace(s.lire("support/imprimantes").maj, "2025-03-12T09:30:00+01:00"))
    s._commit("Imprimantes : inventaire", "claude-code")

    for m in ("git-signature-claude", "git-push", "git-push-force", "fichiers-env"):
        regles.basculer_modele(s, m, auteur="web:admin")
