/* Palette de commandes (⌘K / Ctrl+K) : documents, projets, pages et actions, au clavier.
   Les éléments viennent de /palette, rechargés à chaque ouverture (affichage immédiat avec la liste précédente). */
(function () {
  "use strict";
  var t = UI.t;
  var GROUPES = {contexte: t("Ce document"), recents: t("Récents"), action: t("Actions"), doc: t("Documents"),
                 projet: t("Projets"), page: t("Pages"), recherche: t("Recherche")};
  var LIMITES = {doc: 8, projet: 5, page: 6, action: 4, contexte: 4, recents: 5, recherche: 1};
  var CLE_RECENTS = "palette-recents";
  var mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  var dlg, champ, liste, elements = [], affiches = [], actif = 0, ouverte = false;

  function plier(t) {
    return (t || "").normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[’']/g, "'").toLowerCase();
  }

  function preparer(e) {
    e.kt = plier(e.t);
    e.k = e.kt + " " + plier(e.s);
    return e;
  }

  // Documents ouverts récemment, gardés dans ce navigateur.
  function lireRecents() {
    try { return JSON.parse(localStorage.getItem(CLE_RECENTS)) || []; } catch (err) { return []; }
  }
  function noterVisite() {
    var chemin = location.pathname;
    if (chemin.indexOf("/doc/") !== 0 || location.search.indexOf("version=") !== -1) return;
    var titre = (document.querySelector("h1") || {}).textContent || chemin;
    var recents = lireRecents().filter(function (r) { return r.u !== chemin; });
    recents.unshift({t: titre.trim(), u: chemin});
    try { localStorage.setItem(CLE_RECENTS, JSON.stringify(recents.slice(0, 8))); } catch (err) { /* stockage plein ou refusé */ }
  }

  // Actions liées à la page affichée.
  function elementsContexte() {
    var chemin = location.pathname, res = [];
    if (chemin.indexOf("/doc/") === 0 && location.search.indexOf("version=") === -1) {
      var doc = chemin.slice(5);
      res.push({g: "contexte", t: t("Modifier ce document"), u: "/editer/" + doc});
      res.push({g: "contexte", t: t("Versions précédentes de ce document"), u: chemin + "#versions"});
      res.push({g: "contexte", t: t("Copier le chemin du document"), s: decodeURIComponent(doc), copie: decodeURIComponent(doc)});
    } else if (chemin.indexOf("/projet/") === 0) {
      var projet = chemin.slice(8).split("/").filter(function (x) { return x && ["modifier", "importer", "export"].indexOf(x) === -1; });
      res.push({g: "contexte", t: t("Nouveau document dans ce projet"), u: "/nouveau?projet=" + projet.join("/")});
    }
    return res.map(preparer);
  }

  function score(e, mots) {
    var total = 0;
    for (var i = 0; i < mots.length; i++) {
      var m = mots[i];
      if (e.k.indexOf(m) === -1) return -1;
      var p = e.kt.indexOf(m);
      if (p === 0) total += 30;                                     // début du titre
      else if (p > 0 && /[\s\-—/›(·.]/.test(e.kt.charAt(p - 1))) total += 20;  // début d'un mot du titre
      else if (p > 0) total += 10;                                  // dans le titre
      else total += 3;                                              // dans la précision (projet, chemin)
    }
    if (e.a) total -= 15;                                           // archives après le reste
    return total;
  }

  function calculer(requete) {
    var q = plier(requete).trim(), groupes = {}, ordre;
    if (!q) {
      groupes.contexte = elementsContexte();
      groupes.recents = lireRecents().filter(function (r) { return r.u !== location.pathname; })
        .map(function (r) { return preparer({g: "recents", t: r.t, u: r.u}); });
      groupes.action = elements.filter(function (e) { return e.g === "action"; });
      groupes.page = elements.filter(function (e) { return e.g === "page"; }).slice(0, 4);
      ordre = ["contexte", "recents", "action", "page"];
    } else {
      var mots = q.split(/\s+/), meilleur = {};
      elementsContexte().concat(elements).forEach(function (e) {
        var s = score(e, mots);
        if (s < 0) return;
        (groupes[e.g] = groupes[e.g] || []).push({e: e, s: s});
      });
      Object.keys(groupes).forEach(function (g) {
        groupes[g].sort(function (a, b) { return b.s - a.s; });
        meilleur[g] = groupes[g][0].s;
        groupes[g] = groupes[g].map(function (x) { return x.e; });
      });
      // Le groupe qui contient la meilleure correspondance passe en premier.
      ordre = Object.keys(groupes).sort(function (a, b) { return meilleur[b] - meilleur[a]; });
      groupes.recherche = [preparer({g: "recherche", t: t("Rechercher « {q} » dans le contenu", {q: requete.trim()}),
                                     u: "/?q=" + encodeURIComponent(requete.trim())})];
      ordre.push("recherche");
    }
    var res = [];
    ordre.forEach(function (g) {
      (groupes[g] || []).slice(0, LIMITES[g] || 5).forEach(function (e) { res.push(e); });
    });
    return res;
  }

  function rendre() {
    affiches = calculer(champ.value);
    actif = Math.min(actif, Math.max(affiches.length - 1, 0));
    liste.textContent = "";
    var groupe = null;
    affiches.forEach(function (e, i) {
      if (e.g !== groupe) {
        groupe = e.g;
        var titre = document.createElement("li");
        titre.className = "palette-groupe";
        titre.setAttribute("role", "presentation");
        titre.textContent = GROUPES[groupe] || groupe;
        liste.appendChild(titre);
      }
      var li = document.createElement("li");
      li.id = "palette-option-" + i;
      li.className = "palette-option";
      li.setAttribute("role", "option");
      var libelle = document.createElement("span");
      libelle.className = "palette-titre";
      libelle.textContent = e.t;
      li.appendChild(libelle);
      if (e.s) {
        var s = document.createElement("span");
        s.className = "palette-precision";
        s.textContent = e.s;
        li.appendChild(s);
      }
      if (e.a) {
        var a = document.createElement("span");
        a.className = "pastille";
        a.textContent = t("archive");
        li.appendChild(a);
      }
      li.addEventListener("mousemove", function () { if (actif !== i) { actif = i; marquer(); } });
      li.addEventListener("click", function (ev) { executer(e, ev.metaKey || ev.ctrlKey); });
      liste.appendChild(li);
    });
    if (!affiches.length) {
      var vide = document.createElement("li");
      vide.className = "palette-vide";
      vide.textContent = t("Aucun résultat");
      liste.appendChild(vide);
    }
    marquer();
  }

  function marquer() {
    var options = liste.querySelectorAll(".palette-option");
    for (var i = 0; i < options.length; i++) {
      var oui = i === actif;
      options[i].classList.toggle("actif", oui);
      options[i].setAttribute("aria-selected", oui ? "true" : "false");
      if (oui) {
        champ.setAttribute("aria-activedescendant", options[i].id);
        options[i].scrollIntoView({block: "nearest"});
      }
    }
    if (!options.length) champ.removeAttribute("aria-activedescendant");
  }

  function executer(e, nouvelOnglet) {
    if (!e) return;
    if (e.copie) {
      if (navigator.clipboard) navigator.clipboard.writeText(e.copie);
      fermer();
      return;
    }
    fermer();
    if (window.UI) UI.naviguer(e.u, nouvelOnglet);
    else if (nouvelOnglet) window.open(e.u, "_blank", "noopener");
    else location.href = e.u;
  }

  function charger() {
    return fetch("/palette", {credentials: "same-origin", cache: "no-store", redirect: "error"})
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        elements = d.elements.map(preparer);
        if (ouverte) rendre();
      })
      .catch(function () { /* session expirée ou serveur injoignable : la palette garde ce qu'elle a */ });
  }

  function construire() {
    dlg = document.createElement("dialog");
    dlg.className = "palette";
    dlg.setAttribute("aria-label", t("Palette de commandes"));
    dlg.innerHTML =
      '<div class="palette-saisie"><svg viewBox="0 0 24 24" class="ic" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4-4"/></svg>' +
      '<input type="text" role="combobox" aria-expanded="true" aria-controls="palette-liste" aria-autocomplete="list" ' +
      'autocomplete="off" spellcheck="false">' +
      '<kbd></kbd></div><ul class="palette-liste" id="palette-liste" role="listbox"></ul>' +
      '<div class="palette-pied"><span><kbd>↑</kbd><kbd>↓</kbd> <span></span></span><span><kbd>↵</kbd> <span></span></span>' +
      '<span><kbd>' + (mac ? "⌘" : "Ctrl") + '</kbd><kbd>↵</kbd> <span></span></span></div>';
    var entree = dlg.querySelector("input"), pied = dlg.querySelectorAll(".palette-pied > span > span");
    entree.placeholder = t("Aller à un document, un projet, une page…");
    entree.setAttribute("aria-label", t("Commande ou document"));
    dlg.querySelector(".palette-saisie kbd").textContent = t("Échap");
    dlg.querySelector("ul").setAttribute("aria-label", t("Résultats"));
    pied[0].textContent = t("choisir");
    pied[1].textContent = t("ouvrir");
    pied[2].textContent = t("nouvel onglet");
    document.body.appendChild(dlg);
    champ = dlg.querySelector("input");
    liste = dlg.querySelector("ul");
    champ.addEventListener("input", function () { actif = 0; rendre(); });
    champ.addEventListener("keydown", function (ev) {
      var n = affiches.length;
      if (ev.key === "ArrowDown" || (ev.key === "n" && ev.ctrlKey)) { ev.preventDefault(); if (n) { actif = (actif + 1) % n; marquer(); } }
      else if (ev.key === "ArrowUp" || (ev.key === "p" && ev.ctrlKey)) { ev.preventDefault(); if (n) { actif = (actif - 1 + n) % n; marquer(); } }
      else if (ev.key === "Enter") { ev.preventDefault(); executer(affiches[actif], ev.metaKey || ev.ctrlKey); }
      else if (ev.key === "Tab") { ev.preventDefault(); }
    });
    dlg.addEventListener("close", function () { ouverte = false; });
    dlg.addEventListener("click", function (ev) { if (ev.target === dlg) fermer(); });  // clic sur le fond
  }

  function ouvrir() {
    if (!dlg) construire();
    if (ouverte) return;
    ouverte = true;
    champ.value = "";
    actif = 0;
    rendre();
    dlg.showModal();
    champ.focus();
    charger();
  }

  function fermer() { if (dlg && dlg.open) dlg.close(); }

  document.addEventListener("keydown", function (ev) {
    if (ev.key && ev.key.toLowerCase() === "k" && (ev.metaKey || ev.ctrlKey) && !ev.altKey && !ev.shiftKey) {
      ev.preventDefault();
      if (ouverte) fermer(); else ouvrir();
    }
  });
  document.addEventListener("click", function (ev) {
    var bouton = ev.target.closest && ev.target.closest("[data-palette]");
    if (bouton) { ev.preventDefault(); ouvrir(); }
  });
  // Raccourci affiché selon le système : « ⌘K » sur Mac, « Ctrl K » ailleurs.
  var touches = document.querySelectorAll(".touche-palette");
  for (var i = 0; i < touches.length; i++) touches[i].textContent = mac ? "⌘K" : "Ctrl K";
  noterVisite();
  window.ouvrirPalette = ouvrir;
})();
