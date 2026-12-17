/* Composants de l'application, à la place des composants natifs du navigateur :
   - UI.confirmer(message, options) → Promise<bool> : boîte de dialogue (au lieu de confirm()) ;
   - UI.notifier(message, genre) : notification (au lieu de alert()) ;
   - formulaires : messages d'erreur sous les champs (au lieu des bulles de validation),
     confirmation déclarative avec data-confirmer="…" sur le formulaire ou le bouton d'envoi ;
   - infobulles (au lieu de l'attribut title) ;
   - listes déroulantes (au lieu de <select>, conservé caché pour l'envoi du formulaire) ;
   - menus <details class="deroulant"> refermés par Échap, un clic ailleurs ou le choix d'un lien ;
   - UI.surSortie(fn) / UI.naviguer(url) : confirmation avant de quitter une saisie non enregistrée. */
(function () {
  "use strict";
  var UI = window.UI = {};
  // Textes traduits : window.I18N (injecté par la page) ; sans traduction, le texte français.
  var I18N = window.I18N || {};
  UI.t = function (texte, valeurs) {
    var t = I18N[texte] || texte;
    return valeurs ? t.replace(/\{(\w+)\}/g, function (m, k) { return k in valeurs ? valeurs[k] : m; }) : t;
  };
  UI.tn = function (singulier, pluriel, n, valeurs) {
    var v = valeurs || {}, un = document.documentElement.lang === "fr" ? n <= 1 : n === 1;
    v.n = n;
    return UI.t(un ? singulier : pluriel, v);
  };
  var LETTRE = /[^\W_]/;

  function el(tag, classe, texte) {
    var e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texte != null) e.textContent = texte;
    return e;
  }

  // ------------------------------------------------------------------ boîte de dialogue
  UI.confirmer = function (message, o) {
    o = o || {};
    return new Promise(function (resoudre) {
      var dlg = el("dialog", "ui-dialogue");
      dlg.setAttribute("aria-labelledby", "ui-dialogue-titre");
      dlg.setAttribute("aria-describedby", "ui-dialogue-message");
      var titre = el("h2", null, o.titre || UI.t("Confirmer"));
      titre.id = "ui-dialogue-titre";
      var texte = el("p", "ui-dialogue-message", message);
      texte.id = "ui-dialogue-message";
      var actions = el("div", "ui-dialogue-actions");
      var annuler = el("button", "", o.annuler || UI.t("Annuler"));
      var valider = el("button", o.danger ? "danger-plein" : "primaire", o.bouton || UI.t("Confirmer"));
      annuler.type = valider.type = "button";
      actions.appendChild(annuler);
      actions.appendChild(valider);
      dlg.appendChild(titre);
      dlg.appendChild(texte);
      dlg.appendChild(actions);
      document.body.appendChild(dlg);
      var reponse = false;
      annuler.addEventListener("click", function () { dlg.close(); });
      valider.addEventListener("click", function () { reponse = true; dlg.close(); });
      dlg.addEventListener("click", function (e) { if (e.target === dlg) dlg.close(); });  // clic sur le fond
      dlg.addEventListener("close", function () { dlg.remove(); resoudre(reponse); });
      dlg.showModal();
      (o.danger ? annuler : valider).focus();  // action destructrice : Annuler par défaut
    });
  };

  // ------------------------------------------------------------------ notifications
  var pile;
  UI.notifier = function (message, genre) {
    if (!pile) {
      pile = el("div", "ui-notifications");
      document.body.appendChild(pile);
    }
    var n = el("div", "ui-notification " + (genre || "info"));
    n.setAttribute("role", genre === "erreur" ? "alert" : "status");
    n.appendChild(el("span", null, message));
    var fermer = el("button", "icone-seule", "×");
    fermer.type = "button";
    fermer.setAttribute("aria-label", UI.t("Fermer la notification"));
    fermer.addEventListener("click", function () { n.remove(); });
    n.appendChild(fermer);
    pile.appendChild(n);
    setTimeout(function () { n.classList.add("sortie"); setTimeout(function () { n.remove(); }, 300); }, 6000);
  };

  // ------------------------------------------------------------------ sortie d'une saisie
  var saisieModifiee = null, sortieConfirmee = false;
  UI.surSortie = function (fn) { saisieModifiee = fn; };
  UI.sortieAutorisee = function () { return sortieConfirmee; };
  UI.recharger = function () { sortieConfirmee = true; location.reload(); };
  UI.naviguer = function (url, nouvelOnglet) {
    if (nouvelOnglet) { window.open(url, "_blank", "noopener"); return; }
    if (!saisieModifiee || !saisieModifiee()) { location.href = url; return; }
    UI.confirmer(UI.t("Vos modifications ne sont pas enregistrées : elles seront perdues."),
                 {titre: UI.t("Quitter sans enregistrer ?"), bouton: UI.t("Quitter"), danger: true})
      .then(function (ok) { if (ok) { sortieConfirmee = true; location.href = url; } });
  };
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("a[href]");
    if (!a || !saisieModifiee || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    if (a.target === "_blank" || a.hasAttribute("download")) return;
    var url = new URL(a.href, location.href);
    if (url.origin !== location.origin || (url.pathname === location.pathname && url.search === location.search && url.hash)) return;
    if (!saisieModifiee()) return;
    e.preventDefault();
    UI.naviguer(a.href);
  });

  // ------------------------------------------------------------------ formulaires : validation et confirmation
  function message(c) {
    var v = c.validity;
    if (v.valueMissing) return c.tagName === "SELECT" ? UI.t("Choisissez une valeur.") :
      c.type === "checkbox" ? UI.t("Cochez cette case pour continuer.") : UI.t("Ce champ est obligatoire.");
    if (v.patternMismatch) return c.dataset.erreur || UI.t("Format invalide.");
    if (v.tooShort) return UI.t("Au moins {n} caractères.", {n: c.minLength});
    if (v.tooLong) return UI.t("Au plus {n} caractères.", {n: c.maxLength});
    if (v.typeMismatch) return c.type === "email" ? UI.t("Adresse e-mail invalide.") : UI.t("Adresse invalide.");
    if (v.rangeUnderflow || v.rangeOverflow || v.stepMismatch) return UI.t("Valeur hors des limites permises.");
    return c.dataset.erreur || UI.t("Valeur invalide.");
  }
  function retirerErreur(c) {
    var p = c._uiErreur;
    if (p) { p.remove(); c._uiErreur = null; }
    c.removeAttribute("aria-invalid");
    var cible = c._uiBouton;
    if (cible) cible.removeAttribute("aria-invalid");
  }
  function afficherErreur(c, texte) {
    retirerErreur(c);
    var p = el("p", "ui-erreur-champ", texte);
    p.id = "erreur-" + Math.random().toString(36).slice(2, 9);
    var cible = c._uiBouton || c;
    (c._uiConteneur || c).insertAdjacentElement("afterend", p);
    cible.setAttribute("aria-invalid", "true");
    cible.setAttribute("aria-describedby", p.id);
    c.setAttribute("aria-invalid", "true");
    c._uiErreur = p;
  }
  function valider(form) {
    var premier = null;
    Array.prototype.forEach.call(form.elements, function (c) {
      if (!c.willValidate) return;
      if (c.checkValidity()) { retirerErreur(c); return; }
      afficherErreur(c, message(c));
      premier = premier || c;
    });
    if (premier) (premier._uiBouton || premier).focus();
    return !premier;
  }
  function preparerFormulaire(f) { f.noValidate = true; }
  document.addEventListener("input", function (e) { if (e.target._uiErreur) retirerErreur(e.target); }, true);
  document.addEventListener("change", function (e) { if (e.target._uiErreur) retirerErreur(e.target); }, true);
  document.addEventListener("submit", function (e) {
    var form = e.target, bouton = e.submitter;
    if (form.dataset.uiConfirme) { delete form.dataset.uiConfirme; return; }
    if (!(bouton && bouton.formNoValidate) && !valider(form)) {
      e.preventDefault();
      e.stopImmediatePropagation();
      return;
    }
    var source = bouton && bouton.dataset.confirmer ? bouton : form;
    if (!source.dataset.confirmer) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    UI.confirmer(source.dataset.confirmer, {titre: source.dataset.confirmerTitre, bouton: source.dataset.confirmerBouton,
                                            danger: source.hasAttribute("data-confirmer-danger")})
      .then(function (ok) {
        if (!ok) return;
        form.dataset.uiConfirme = "1";
        if (form.requestSubmit) form.requestSubmit(bouton || undefined); else form.submit();
      });
  }, true);

  // ------------------------------------------------------------------ infobulles
  var bulle, porteur, minuterie;
  function convertirTitre(e) {
    var t = e.getAttribute("title");
    if (!t) return;
    e.dataset.bulle = t;
    e.removeAttribute("title");
    if (!e.hasAttribute("aria-label") && !e.textContent.trim()) e.setAttribute("aria-label", t);
  }
  function montrerBulle(e) {
    porteur = e;
    if (!bulle) {
      bulle = el("div", "ui-bulle");
      bulle.id = "ui-bulle";
      bulle.setAttribute("role", "tooltip");
      document.body.appendChild(bulle);
    }
    bulle.textContent = e.dataset.bulle;
    bulle.classList.add("visible");
    e.setAttribute("aria-describedby", (e.getAttribute("aria-describedby") || "").replace("ui-bulle", "").trim() + " ui-bulle");
    var r = e.getBoundingClientRect(), b = bulle.getBoundingClientRect();
    var haut = r.top - b.height - 8, gauche = r.left + r.width / 2 - b.width / 2;
    if (haut < 8) haut = r.bottom + 8;  // pas de place au-dessus : en dessous
    gauche = Math.max(8, Math.min(gauche, window.innerWidth - b.width - 8));
    bulle.style.top = (haut + window.scrollY) + "px";
    bulle.style.left = (gauche + window.scrollX) + "px";
  }
  function cacherBulle() {
    clearTimeout(minuterie);
    if (bulle) bulle.classList.remove("visible");
    if (porteur) {
      var d = (porteur.getAttribute("aria-describedby") || "").replace("ui-bulle", "").trim();
      if (d) porteur.setAttribute("aria-describedby", d); else porteur.removeAttribute("aria-describedby");
    }
    porteur = null;
  }
  document.addEventListener("mouseover", function (e) {
    var t = e.target.closest && e.target.closest("[title],[data-bulle]");
    if (t) convertirTitre(t);
    if (t === porteur) return;
    cacherBulle();
    if (t && t.dataset.bulle) minuterie = setTimeout(function () { montrerBulle(t); }, 400);
  });
  document.addEventListener("focusin", function (e) {
    var t = e.target.closest && e.target.closest("[title],[data-bulle]");
    cacherBulle();
    if (!t) return;
    convertirTitre(t);
    if (t.dataset.bulle && t.matches(":focus-visible")) montrerBulle(t);
  });
  document.addEventListener("focusout", cacherBulle);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") cacherBulle(); });
  window.addEventListener("scroll", cacherBulle, true);

  // Lien « Retour » (data-retour) : page précédente s'il y en a une, sinon son adresse (href).
  document.addEventListener("click", function (e) {
    var lien = e.target.closest && e.target.closest("a[data-retour]");
    if (lien && history.length > 1) { e.preventDefault(); history.back(); }
  });

  // ------------------------------------------------------------------ menus (<details class="deroulant">)
  // Comme un menu : Échap le referme (focus rendu au bouton), un clic ailleurs ou sur un lien du menu aussi.
  function menusOuverts() { return Array.prototype.slice.call(document.querySelectorAll("details.deroulant[open]")); }
  document.addEventListener("click", function (e) {
    var lien = e.target.closest && e.target.closest("a[href]");
    menusOuverts().forEach(function (d) {
      if (!d.contains(e.target) || (lien && d.contains(lien))) d.open = false;
    });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape" || document.querySelector("dialog[open]")) return;
    var menus = menusOuverts();
    if (!menus.length) return;
    var d = menus[menus.length - 1];
    var avaitFocus = d.contains(document.activeElement);
    d.open = false;
    var bouton = d.querySelector("summary");
    if (bouton && avaitFocus) bouton.focus();
  });

  // ------------------------------------------------------------------ listes déroulantes
  var ouverte = null;
  function fermerListe(retourFocus) {
    if (!ouverte) return;
    var o = ouverte;
    ouverte = null;
    o.liste.hidden = true;
    o.bouton.setAttribute("aria-expanded", "false");
    if (retourFocus) o.bouton.focus();
  }
  function ameliorerSelect(sel) {
    if (sel.multiple || sel.dataset.uiSelect || sel.size > 1) return;
    sel.dataset.uiSelect = "1";
    var conteneur = el("div", "ui-select");
    var bouton = el("button", "ui-select-bouton");
    var libelle = el("span", "ui-select-valeur");
    var liste = el("ul", "ui-select-liste");
    var id = "ui-liste-" + Math.random().toString(36).slice(2, 9);
    bouton.type = "button";
    bouton.setAttribute("aria-haspopup", "listbox");
    bouton.setAttribute("aria-expanded", "false");
    bouton.setAttribute("aria-controls", id);
    if (sel.disabled) bouton.disabled = true;
    bouton.appendChild(libelle);
    bouton.insertAdjacentHTML("beforeend", '<svg viewBox="0 0 24 24" class="ic" aria-hidden="true"><path d="M7 10l5 5 5-5"/></svg>');
    liste.id = id;
    liste.setAttribute("role", "listbox");
    liste.setAttribute("tabindex", "-1");
    liste.hidden = true;
    sel.parentNode.insertBefore(conteneur, sel);
    conteneur.appendChild(bouton);
    conteneur.appendChild(liste);
    conteneur.appendChild(sel);
    sel.classList.add("ui-select-natif");
    sel.tabIndex = -1;
    sel.setAttribute("aria-hidden", "true");
    sel._uiBouton = bouton;
    sel._uiConteneur = conteneur;
    var actif = 0, options = [];

    function rafraichir() {
      liste.textContent = "";
      options = Array.prototype.map.call(sel.options, function (opt, i) {
        var li = el("li", "ui-select-option", opt.textContent.replace(/^\s+/, ""));
        li.id = id + "-" + i;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", opt.selected ? "true" : "false");
        if (/^\s/.test(opt.textContent)) li.classList.add("retrait");
        if (opt.disabled) li.setAttribute("aria-disabled", "true");
        li.addEventListener("mousedown", function (e) { e.preventDefault(); });
        li.addEventListener("click", function () { if (!opt.disabled) { choisir(i); fermerListe(true); } });
        li.addEventListener("mousemove", function () { marquer(i); });
        liste.appendChild(li);
        return li;
      });
      var choisie = sel.options[sel.selectedIndex];
      libelle.textContent = choisie ? choisie.textContent.replace(/^\s+/, "") : "";
      libelle.classList.toggle("ui-select-vide", !choisie || choisie.value === "");
    }
    function marquer(i) {
      if (!options.length) return;
      actif = (i + options.length) % options.length;
      options.forEach(function (li, k) { li.classList.toggle("actif", k === actif); });
      liste.setAttribute("aria-activedescendant", options[actif].id);
      options[actif].scrollIntoView({block: "nearest"});
    }
    function choisir(i) {
      if (sel.selectedIndex === i) { rafraichir(); return; }
      sel.selectedIndex = i;
      rafraichir();
      sel.dispatchEvent(new Event("input", {bubbles: true}));
      sel.dispatchEvent(new Event("change", {bubbles: true}));
    }
    function ouvrir() {
      if (ouverte && ouverte.liste !== liste) fermerListe(false);
      rafraichir();
      ouverte = {liste: liste, bouton: bouton};
      liste.hidden = false;
      bouton.setAttribute("aria-expanded", "true");
      marquer(Math.max(sel.selectedIndex, 0));
      liste.focus();
    }
    bouton.addEventListener("click", function () { if (liste.hidden) ouvrir(); else fermerListe(true); });
    bouton.addEventListener("keydown", function (e) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].indexOf(e.key) !== -1) { e.preventDefault(); ouvrir(); }
    });
    var frappe = "", frappeMinuterie;
    liste.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown") { e.preventDefault(); marquer(actif + 1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); marquer(actif - 1); }
      else if (e.key === "Home") { e.preventDefault(); marquer(0); }
      else if (e.key === "End") { e.preventDefault(); marquer(options.length - 1); }
      else if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        if (!sel.options[actif].disabled) { choisir(actif); fermerListe(true); }
      }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); fermerListe(true); }
      else if (e.key === "Tab") { fermerListe(false); }
      else if (e.key.length === 1 && LETTRE.test(e.key)) {  // aller à l'option qui commence par les lettres tapées
        clearTimeout(frappeMinuterie);
        frappe += e.key.toLowerCase();
        frappeMinuterie = setTimeout(function () { frappe = ""; }, 700);
        for (var k = 0; k < options.length; k++) {
          if (options[k].textContent.toLowerCase().indexOf(frappe) === 0) { marquer(k); break; }
        }
      }
    });
    liste.addEventListener("blur", function () { setTimeout(function () {
      if (ouverte && ouverte.liste === liste && !conteneur.contains(document.activeElement)) fermerListe(false);
    }, 0); });
    sel.addEventListener("change", rafraichir);
    if (sel.form) sel.form.addEventListener("reset", function () { setTimeout(rafraichir, 0); });
    rafraichir();
  }
  document.addEventListener("mousedown", function (e) {
    if (ouverte && !ouverte.liste.parentNode.contains(e.target)) fermerListe(false);
  });

  // ------------------------------------------------------------------ application à la page (et aux ajouts)
  function appliquer(racine) {
    if (racine.nodeType !== 1) return;
    var formulaires = racine.matches("form") ? [racine] : [];
    formulaires.concat(Array.prototype.slice.call(racine.querySelectorAll("form"))).forEach(preparerFormulaire);
    var selects = racine.matches("select") ? [racine] : [];
    selects.concat(Array.prototype.slice.call(racine.querySelectorAll("select"))).forEach(ameliorerSelect);
    var titres = racine.hasAttribute("title") ? [racine] : [];
    titres.concat(Array.prototype.slice.call(racine.querySelectorAll("[title]"))).forEach(convertirTitre);
  }
  function demarrer() {
    appliquer(document.body);
    new MutationObserver(function (mutations) {
      mutations.forEach(function (m) { Array.prototype.forEach.call(m.addedNodes, appliquer); });
    }).observe(document.body, {childList: true, subtree: true});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", demarrer);
  else demarrer();
})();
