"""Données fictives en anglais : Hélianthe Industries, PME imaginaire (lancé par donnees_demo.py)."""
from app import regles


def remplir(s, A):
    s.ecrire("directives", """# Global directives

Instructions that apply to every conversation, whatever the client.

## Language
- Answer in English; technical identifiers in their original form.

## Changes
- No change in production without a service desk ticket (`SUP-…`).
- Maintenance window: Tuesday 12:30 – 13:30, and Thursday evening after 7 pm.
- Every firewall change is recorded in `infrastructure/network/status`.

## Git
- Commits under the person's own identity; never push without approval.
""", titre="Global directives", auteur=A)

    s.creer_projet("infrastructure", "Infrastructure", "Network, servers and backups for the head office and the plant")
    s.creer_projet("network", "Network", "LAN, VLANs, firewall and VPN", parent="infrastructure")
    s.creer_projet("servers", "Servers", "Hypervisors, virtual machines and storage", parent="infrastructure")
    s.creer_projet("erp", "ERP & production", "Odoo ERP, manufacturing orders and traceability")
    s.creer_projet("website", "Website", "Company website and spare parts shop")
    s.creer_projet("support", "Support", "Laptops, accounts and user requests")
    s.creer_projet("procedures", "Procedures", "Reusable know-how")

    s.ecrire("infrastructure/resume", """# Infrastructure — summary sheet

Hélianthe Industries: 85 people, head office in Lyon, plant in Meyzieu (site-to-site VPN).

| Machine | Name / IP | Role |
|---|---|---|
| Head office firewall | `fw-hq` / `10.20.0.1` | Inter-VLAN routing, VPN |
| Hypervisor 1 | `pve-01` / `10.20.0.11` | Proxmox VE, 14 VMs |
| File server | `file-server` / `10.20.0.12` | SMB shares, quotas |
| ERP | `erp-prod` / `10.20.0.30` | Odoo 18, PostgreSQL |
| Backup | `nas-backup` / `10.20.0.40` | Daily backups, off-site copy |

**Access**: bastion `bastion.helianthe.example`, named accounts, MFA required.
**Internal DNS**: `corp.helianthe.example`, served by both domain controllers.
""", titre="Infrastructure — summary sheet", auteur=A)

    s.ecrire("infrastructure/network/resume", """# Network — summary sheet

| VLAN | Network | Use |
|---|---|---|
| 10 | `10.20.0.0/24` | Servers |
| 20 | `10.20.10.0/23` | Head office workstations |
| 30 | `10.30.0.0/24` | Plant PLCs (isolated) |
| 99 | `10.20.99.0/24` | Guest Wi-Fi |

Site-to-site VPN head office ↔ plant (IPsec), remote-access VPN for 22 users.
""", titre="Network — summary sheet", auteur=A)

    s.ecrire("infrastructure/network/status", """# Network — status

## Firewall

- Rules reviewed in October; the PLCs (VLAN 30) have no Internet access.
- Firmware update scheduled for the next maintenance window.

## VPN

- Site-to-site head office ↔ plant: IPsec IKEv2, two links (fibre + 4G backup).
- Remote users: VPN client deployed by GPO, MFA authentication.

## Known pitfalls

- After failing over to the 4G link, the ERP is slow from the plant: this is expected.
- Guest Wi-Fi is switched off at night (10 pm – 6 am).
""", titre="Network — status", auteur=A)

    s.ecrire("infrastructure/servers/status", """# Servers — status

## Machine sheet: pve-01

| Item | Value |
|---|---|
| Model | 2U server, 2 × 16 cores, 512 GB |
| Storage | ZFS mirror, 8 × 3.84 TB SSD |
| Version | Proxmox VE 9 |

## Main virtual machines

- `erp-prod` — Odoo and PostgreSQL;
- `file-server` — SMB shares;
- `dc-01`, `dc-02` — domain controllers;
- `monitoring` — Zabbix.

> The file server `file-server` / `10.20.0.13` was migrated to pve-01 in September.

## Backups

```
daily   21:00  critical VMs  → nas-backup
weekly  Sat.   full copy     → off-site storage
```
""", titre="Servers — status", auteur=A)

    s.ecrire("infrastructure/decisions", """# Decisions — Infrastructure

## 2026-11-04 — Replacing the plant switches

The 2015 switches are no longer supported; they are replaced by managed PoE models.
Budget approved by the committee.

## 2026-09-15 — Proxmox rather than renewing licences

Cost divided by three, skills already in the team.
""", titre="Decision log", auteur=A)

    s.ecrire("erp/resume", """# ERP & production — summary sheet

- **Odoo 18** on `erp-prod`, local PostgreSQL 17 database.
- Modules: sales, purchasing, inventory, manufacturing (MRP), quality.
- 48 users; 6 shop-floor terminals to report manufacturing orders.
- Provider: Odoo integrator, yearly maintenance contract.
""", titre="ERP & production — summary sheet", auteur=A)
    s.ecrire("erp/traceability", """# Batch traceability

## Principle

Each manufacturing order consumes material batches; the batch number is printed on the label.

## Product recall

1. Look up the material batch in **Inventory › Traceability**.
2. Export the list of affected manufacturing orders and deliveries.
3. Notify the quality team.
""", titre="Batch traceability", auteur=A)
    s.ecrire("website/resume", """# Website — summary sheet

- Company website and spare parts shop: `www.helianthe.example`.
- Shared hosting, deployed with Git (`main` branch).
- Card payments through the payment provider; no card numbers stored on our side.
""", titre="Website — summary sheet", auteur=A)
    s.ecrire("support/resume", """# Support — summary sheet

- Service desk: `SUP` queue; target response time 4 business hours.
- Devices: 70 laptops, 15 shop-floor desktops; inventory in the asset management tool.
- Arrivals / departures: procedure `procedures/new-employee`.
""", titre="Support — summary sheet", auteur=A)
    s.ecrire("support/printers", """# Printers

| Printer | IP | Location |
|---|---|---|
| Reception copier | `10.20.10.50` | Head office, ground floor |
| Shop-floor labels | `10.30.0.60` | Plant, shipping desk |
""", titre="Printers", auteur=A)
    s.ecrire("procedures/new-employee", """# New employee

1. Create the account in the directory (department group).
2. Prepare the laptop: standard image, encryption, VPN client.
3. Grant ERP access according to the profile requested by the manager.
4. Hand over the equipment and have the IT charter signed.
""", titre="New employee", auteur=A)
    s.ecrire("procedures/restart-erp", """# Restart the ERP

1. Warn the shop floor (the order terminals disconnect).
2. `systemctl restart odoo` on `erp-prod`.
3. Check the login page and a test manufacturing order report.
""", titre="Restart the ERP", auteur=A)

    s.ecrire("procedures/resume", """# Procedures — summary sheet

The IT team's reusable know-how: arrivals, restarts, product recalls.
""", titre="Procedures — summary sheet", auteur=A)
    s.ecrire("infrastructure/servers/resume", """# Servers — summary sheet

One Proxmox hypervisor (`pve-01`), 14 VMs; daily backup to `nas-backup`.
""", titre="Servers — summary sheet", auteur=A)

    # Un document ancien : signalé « à revérifier »
    f = s._fichier("support/printers")
    f.write_text(f.read_text().replace(s.lire("support/printers").maj, "2025-03-12T09:30:00+01:00"))
    s._commit("Printers: inventory", "claude-code")

    for m in ("git-signature-claude", "git-push", "git-push-force", "fichiers-env"):
        regles.basculer_modele(s, m, auteur="web:admin")
