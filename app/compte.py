"""Compte de l'interface web : identifiant + mot de passe haché, sessions par cookie signé.

Le compte est stocké dans <DATA_DIR>/.web/compte.json (hors du dépôt Git du contexte).
Mot de passe oublié :

    docker compose exec web python -m app.compte reinitialiser

puis ouvrir l'interface : elle redemande la création du compte.

Créer le compte exige un jeton d'installation, tiré au premier affichage de la page et écrit dans
le journal du conteneur (docker compose logs web) : sans lui, le premier venu sur le réseau pourrait
prendre une installation neuve. Il n'existe qu'en mémoire et change à chaque redémarrage.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path

from .i18n import _

log = logging.getLogger("contexte.compte")

ITERATIONS = 600_000
COOKIE = "mcp_session"
DUREE_LONGUE = 30 * 24 * 3600   # « Rester connecté »
DUREE_COURTE = 12 * 3600
MDP_MIN = 10
ECHECS_MAX, BLOCAGE = 5, 300    # 5 échecs → 5 minutes de blocage (par adresse IP)
ADRESSES_SUIVIES = 10_000       # au-delà, les adresses dont le délai est écoulé sont oubliées
IDENTIFIANT_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")


class ErreurCompte(ValueError):
    pass


def _hacher(mdp: str, sel: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", mdp.encode(), sel, ITERATIONS).hex()


def _b64(texte: str) -> str:
    return base64.urlsafe_b64encode(texte.encode()).decode().rstrip("=")


def _deb64(texte: str) -> str:
    return base64.urlsafe_b64decode(texte + "=" * (-len(texte) % 4)).decode()


class Comptes:
    def __init__(self, racine: str | os.PathLike | None = None):
        racine = Path(racine or os.environ.get("DATA_DIR", "/data"))
        self.fichier = racine / ".web" / "compte.json"
        self._verrou = threading.Lock()
        self._echecs: dict[str, tuple[int, float]] = {}
        self._jeton_installation: str | None = None

    # ------------------------------------------------------------ stockage
    def lire(self) -> dict | None:
        try:
            return json.loads(self.fichier.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def existe(self) -> bool:
        return self.fichier.exists()

    def _ecrire(self, donnees: dict) -> None:
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.fichier.parent, 0o700)
        tmp = self.fichier.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(donnees, f)
        os.replace(tmp, self.fichier)

    @staticmethod
    def _valider_mdp(mdp: str, confirmation: str) -> None:
        if len(mdp) < MDP_MIN:
            raise ErreurCompte(_("Mot de passe trop court ({n} caractères minimum).", n=MDP_MIN))
        if mdp != confirmation:
            raise ErreurCompte(_("Les deux mots de passe ne correspondent pas."))

    def jeton_installation(self) -> str:
        """Jeton exigé pour créer le compte, tiré au premier besoin et écrit dans le journal du
        conteneur (niveau INFO : pas recopié dans le journal de l'application, lisible par tous
        ceux qui se connectent)."""
        with self._verrou:
            if self._jeton_installation is None:
                self._jeton_installation = secrets.token_urlsafe(18)
                log.info("Création du compte : ouvrir /installation?jeton=%s sur cette interface "
                         "(jeton valable jusqu'à la création du compte ou au redémarrage)", self._jeton_installation)
            return self._jeton_installation

    def jeton_installation_valide(self, jeton: str) -> bool:
        attendu = self.jeton_installation()
        return hmac.compare_digest((jeton or "").strip().encode(), attendu.encode())

    def creer(self, utilisateur: str, mdp: str, confirmation: str, jeton: str) -> None:
        if not self.jeton_installation_valide(jeton):
            raise ErreurCompte(_("Jeton d'installation incorrect : il figure dans le journal du conteneur (docker compose logs web)."))
        utilisateur = utilisateur.strip()
        if not IDENTIFIANT_RE.match(utilisateur):
            raise ErreurCompte(_("Identifiant invalide (lettres, chiffres, . _ @ -)."))
        self._valider_mdp(mdp, confirmation)
        with self._verrou:
            if self.existe():
                raise ErreurCompte(_("Le compte existe déjà."))
            sel = secrets.token_bytes(16)
            self._ecrire({"utilisateur": utilisateur, "sel": sel.hex(), "hash": _hacher(mdp, sel),
                          "secret": secrets.token_hex(32)})
            self._jeton_installation = None

    def changer_mdp(self, ancien: str, nouveau: str, confirmation: str) -> None:
        compte = self.lire()
        if not compte or not self.verifier(compte["utilisateur"], ancien):
            raise ErreurCompte(_("Mot de passe actuel incorrect."))
        self._valider_mdp(nouveau, confirmation)
        sel = secrets.token_bytes(16)
        # nouveau secret : toutes les autres sessions sont fermées
        compte.update(sel=sel.hex(), hash=_hacher(nouveau, sel), secret=secrets.token_hex(32))
        with self._verrou:
            self._ecrire(compte)

    def reinitialiser(self) -> bool:
        try:
            self.fichier.unlink()
            return True
        except FileNotFoundError:
            return False

    # ------------------------------------------------------------ vérification
    def verifier(self, utilisateur: str, mdp: str) -> bool:
        compte = self.lire()
        if not compte:
            return False
        calcule = _hacher(mdp, bytes.fromhex(compte["sel"]))
        ok_mdp = hmac.compare_digest(calcule, compte["hash"])
        ok_user = hmac.compare_digest(utilisateur.strip().lower().encode(), compte["utilisateur"].lower().encode())
        return ok_mdp and ok_user

    def bloque(self, ip: str) -> int:
        """Secondes restantes de blocage pour cette adresse (0 = autorisée)."""
        nb, fin = self._echecs.get(ip, (0, 0.0))
        reste = int(fin - time.time())
        return reste if nb >= ECHECS_MAX and reste > 0 else 0

    def noter_echec(self, ip: str) -> None:
        nb, fin = self._echecs.get(ip, (0, 0.0))
        if nb >= ECHECS_MAX and fin <= time.time():
            nb = 0
        nb += 1
        self._echecs[ip] = (nb, time.time() + BLOCAGE)
        if len(self._echecs) > ADRESSES_SUIVIES:
            self._oublier()

    def _oublier(self) -> None:
        """Mémoire bornée : retire les adresses dont le délai est écoulé, puis, s'il en reste trop,
        les moins récentes."""
        maintenant = time.time()
        self._echecs = {ip: e for ip, e in self._echecs.items() if e[1] > maintenant}
        if len(self._echecs) > ADRESSES_SUIVIES:
            recentes = sorted(self._echecs.items(), key=lambda kv: kv[1][1])[-ADRESSES_SUIVIES:]
            self._echecs = dict(recentes)

    def noter_succes(self, ip: str) -> None:
        self._echecs.pop(ip, None)

    # ------------------------------------------------------------ sessions
    def ouvrir_session(self, longue: bool) -> tuple[str, int]:
        compte = self.lire()
        if not compte:
            raise ErreurCompte(_("Aucun compte."))
        duree = DUREE_LONGUE if longue else DUREE_COURTE
        corps = f"{_b64(compte['utilisateur'])}.{int(time.time()) + duree}"
        signature = hmac.new(bytes.fromhex(compte["secret"]), corps.encode(), hashlib.sha256).hexdigest()
        return f"{corps}.{signature}", duree

    def session(self, valeur: str | None) -> str | None:
        """Utilisateur de la session si le cookie est valide et non expiré."""
        compte = self.lire()
        if not compte or not valeur or valeur.count(".") != 2:
            return None
        u, expiration, signature = valeur.split(".")
        attendue = hmac.new(bytes.fromhex(compte["secret"]), f"{u}.{expiration}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, attendue):
            return None
        try:
            if int(expiration) < time.time():
                return None
            return _deb64(u)
        except ValueError:
            return None


if __name__ == "__main__":
    if sys.argv[1:] == ["reinitialiser"]:
        ok = Comptes().reinitialiser()
        print("Compte supprimé : ouvrir l'interface, puis l'adresse /installation?jeton=… que le journal du "
              "conteneur affiche alors (docker compose logs web)." if ok else "Aucun compte à supprimer.")
        sys.exit(0)
    print(__doc__)
    sys.exit(1)
