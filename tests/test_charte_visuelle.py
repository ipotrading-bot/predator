"""
tests/test_charte_visuelle.py — la finition du dashboard, gardée par mesure.

Le 2026-12-12 l'opérateur demande de moderniser l'interface. Le constat qui
a commandé le reste : aucune page ne déclarait `color-scheme: dark`, et les
deux gris de texte étaient presque invisibles tels que codés (`--t3` à 1,3:1
sur une carte, `--t2` à 2,9:1). Le mode nuit de son navigateur les réécrivait
en clair : il voyait la ligue plus claire que le match, un écran que
personne n'avait écrit, différent d'un navigateur à l'autre.

Ce fichier garde ce qui ne se voit pas en relisant un diff : le thème
déclaré, le contraste CALCULÉ des jetons, le plancher de taille, les icônes
dessinées. Tests purs : lecture des fichiers, aucun rendu.
"""
import json
import re
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
CSS = (RACINE / "api" / "static" / "css" / "predator.css").read_text(encoding="utf-8")
GABARITS = {p.name: p.read_text(encoding="utf-8")
            for p in sorted((RACINE / "templates").glob("*.html"))}
MANIFESTE = json.loads((RACINE / "api" / "static" / "manifest.json").read_text(encoding="utf-8"))


def _jeton(nom: str) -> str:
    m = re.search(rf"^\s*--{re.escape(nom)}:\s*(#[0-9A-Fa-f]{{6}})\s*;", CSS, re.M)
    assert m, f"--{nom} n'est plus une couleur hexadécimale de :root"
    return m.group(1)


def _luminance(hexa: str) -> float:
    def canal(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hexa[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * canal(r) + 0.7152 * canal(g) + 0.0722 * canal(b)


def _contraste(texte: str, fond: str) -> float:
    a, b = sorted((_luminance(texte), _luminance(fond)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def _sans_commentaires(src: str) -> str:
    src = re.sub(r"\{#.*?#\}", "", src, flags=re.S)
    return re.sub(r"/\*.*?\*/", "", src, flags=re.S)


def test_les_six_gabarits_sont_gardes():
    # Un gabarit ajouté sans passer ici ne serait couvert par aucun des tests
    # ci-dessous : ils bouclent sur GABARITS, donc ils le prennent d'office.
    assert len(GABARITS) >= 6


def test_le_theme_sombre_est_declare_partout():
    assert re.search(r":root\s*\{[^}]*color-scheme:\s*dark", CSS), (
        "sans `color-scheme: dark`, le mode nuit du navigateur réécrit les couleurs")
    for nom, src in GABARITS.items():
        assert '<meta name="color-scheme" content="dark">' in src, nom


def test_les_gris_de_texte_se_lisent_sans_l_aide_du_navigateur():
    carte = _jeton("bg1")
    assert _contraste(_jeton("t2"), carte) >= 4.5, "--t2 : texte secondaire, 4,5:1 au moins"
    assert _contraste(_jeton("t3"), carte) >= 3.0, "--t3 : décor et tertiaire, 3:1 au moins"
    # La hiérarchie reste dans l'ordre : t1 > t2 > t3.
    assert (_luminance(_jeton("t1")) > _luminance(_jeton("t2")) > _luminance(_jeton("t3")))


ECHELLE = ("cap", "sub", "txt", "tit", "cle")  # du plus discret au plus important


def _taille_jeton(nom: str) -> float:
    return float(re.search(rf"--fs-{nom}:\s*([\d.]+)px", CSS).group(1))


def _taille(selecteur: str) -> float:
    """Taille posée par la PREMIÈRE règle de ce sélecteur (la règle de base,
    avant les variantes de média), jeton résolu."""
    bloc = re.search(rf"^{re.escape(selecteur)}\s*\{{([^}}]*)\}}", _sans_commentaires(CSS), re.M).group(1)
    m = re.search(r"font-size:\s*(?:var\(--fs-(\w+)\)|([\d.]+)px)", bloc)
    return _taille_jeton(m.group(1)) if m.group(1) else float(m.group(2))


def test_les_tailles_de_texte_sortent_de_l_echelle():
    """Demande opérateur du 2026-12-12 : « équilibre les tailles de police ».
    Dix-sept tailles vivaient côte à côte (10, 10.5, 11, 11.5, 12…), chacune
    choisie règle par règle : la date du match s'est retrouvée plus petite que
    le badge voisin. Sous 18 px, une taille est un RÔLE de l'échelle, jamais
    un nombre ; au-dessus, ce sont les titres et les grands chiffres."""
    tailles = [_taille_jeton(n) for n in ECHELLE]
    assert tailles == sorted(tailles) and len(set(tailles)) == len(tailles), tailles
    assert tailles[0] >= 11, "plancher de lecture sur téléphone : 11 px"
    sources = {"predator.css": CSS, **GABARITS}
    for nom, src in sources.items():
        src = re.sub(r"--fs-\w+:\s*[\d.]+px", "", _sans_commentaires(src))
        for m in re.finditer(r"font(?:-size)?:\s*(?:[\w-]+ )*?([\d.]+)px", src):
            assert float(m.group(1)) >= 18, f"{nom} : {m.group(0)} — prendre un jeton --fs-*"


def test_la_page_systeme_suit_le_meme_plancher():
    """/system est compilée depuis assets/system.jsx (tailles Tailwind) : elle
    ne lit pas l'échelle, le plancher y est gardé à part."""
    jsx = (RACINE / "assets" / "system.jsx").read_text(encoding="utf-8")
    for m in re.finditer(r"text-\[([\d.]+)px\]", jsx):
        assert float(m.group(1)) >= 11, m.group(0)


def test_quand_et_quoi_parier_dominent_la_ligne():
    """« date et heure trop petit alors que c'est super important » (opérateur,
    2026-12-12) : la date était en 10 px, sous le badge. Ce qui se JOUE
    (sélection, cote, edge) est au sommet de l'échelle ; QUAND (date et heure)
    et QUEL match juste dessous ; aucun badge ni compte à rebours au-dessus."""
    cle, tit = _taille_jeton("cle"), _taille_jeton("tit")
    for sel in (".sig-team", ".sig-odd", ".sig-edge"):
        assert _taille(sel) == cle, sel
    for sel in (".sig-date", ".sig-match", ".h-match", ".h-quand"):
        assert _taille(sel) == tit, sel
    for sel in (".sig-badge", ".sig-cd", ".sig-league", ".sig-age", ".leg-mkt"):
        assert _taille(sel) < tit, sel
    # Date et compte à rebours : un bloc insécable (sinon, ligne pleine, le
    # compte à rebours tombait seul à la ligne suivante).
    assert re.search(r"\.sig-quand\s*\{[^}]*white-space:\s*nowrap", CSS)
    assert re.search(r'<span class="sig-quand">.*?class="sig-date tloc".*?class="sig-cd"', GABARITS["index.html"], re.S)
    # Sur /wiz (matchs À VENIR) la date ET l'heure sont en clair dans la ligne,
    # plus le jour seul sous la cote avec l'heure en infobulle.
    wiz = _sans_commentaires(GABARITS["wiz.html"])
    assert re.search(r'class="h-quand tloc" data-iso="\{\{ p\.match_time \}\}"', wiz)
    assert "querySelectorAll('.tloc[data-iso]')" in wiz


def test_la_barre_d_etat_prend_la_couleur_du_fond():
    fond = _jeton("bg").lower()
    for nom, src in GABARITS.items():
        m = re.search(r'<meta name="theme-color" content="(#[0-9A-Fa-f]{6})">', src)
        assert m and m.group(1).lower() == fond, nom
    assert MANIFESTE["theme_color"].lower() == fond
    assert MANIFESTE["background_color"].lower() == fond


def test_les_icones_sont_dessinees_pas_des_glyphes_de_police():
    index = _sans_commentaires(GABARITS["index.html"])
    index = re.sub(r"^\s*//.*$", "", index, flags=re.M)
    # Chevron de ligne, flèche de scan, triangle d'alerte, sablier : leur
    # dessin dépendait de la police du téléphone.
    for glyphe in ("&#9654;", "&#9658;", "&#8635;", "&#10005;", "▶", "►", "↻", "⚠", "⏳"):
        assert glyphe not in index, glyphe
    # Toute icône posée dans un gabarit a son dessin dans la feuille de style.
    for nom, src in GABARITS.items():
        for ic in set(re.findall(r"\bic-([a-z]+)\b", _sans_commentaires(src))):
            assert re.search(rf"^\s*--i-{ic}:\s*url\(", CSS, re.M), f"{nom} : .ic-{ic} sans dessin"
            assert re.search(rf"^\.ic-{ic}\s*\{{", CSS, re.M), f"{nom} : .ic-{ic} sans règle"


def test_chaque_gabarit_charge_les_polices_que_la_feuille_de_style_nomme():
    """Geist depuis le 2026-12-12 (choix opérateur). Le nom vit à deux
    endroits — `--font` / `--font-data` et le lien Google Fonts de chaque
    gabarit : changer l'un sans l'autre fait retomber la page sur la police
    du système, sans erreur nulle part."""
    for jeton in ("font", "font-data"):
        m = re.search(rf"^\s*--{jeton}:\s*'([^']+)'", CSS, re.M)
        assert m, f"--{jeton} ne commence plus par une famille nommée"
        famille = "family=" + m.group(1).replace(" ", "+") + ":"
        for nom, src in GABARITS.items():
            liens = re.findall(r'href="(https://fonts\.googleapis\.com/css2[^"]+)"', src)
            assert len(liens) == 1, f"{nom} : un seul lien de polices attendu"
            assert famille in liens[0], f"{nom} ne charge pas {m.group(1)}"
    # Aucune famille écrite en dur dans un gabarit : tout passe par les jetons.
    for nom, src in GABARITS.items():
        assert re.search(r"font-family:\s*'", _sans_commentaires(src)) is None, nom


def test_plus_aucune_chasse_fixe():
    """Décision opérateur du 2026-12-12, après avoir vu Geist + Geist Mono en
    production : « aucune trace des anciennes polices, change-les toutes ».
    Les chiffres en chasse fixe gardaient l'allure d'avant. Une seule
    famille ; l'alignement des chiffres vient de `tabular-nums` sur `body`."""
    css = _sans_commentaires(CSS)
    for nom, src in {"predator.css": css, **{n: _sans_commentaires(s) for n, s in GABARITS.items()}}.items():
        for trace in ("Mono", "monospace", "Inter:", "'Inter'", "JetBrains"):
            assert trace not in src, f"{nom} : {trace}"
    familles = {j: re.search(rf"^\s*--{j}:\s*([^;]+);", css, re.M).group(1).strip()
                for j in ("font", "font-data")}
    assert familles["font"] == familles["font-data"], familles
    assert re.search(r"body\s*\{[^}]*font-variant-numeric:\s*tabular-nums", css)


def test_l_intitule_du_match_se_lit():
    """Demande opérateur du 2026-12-12 : « plus grand, plus lisible ». Il
    était en 11 px gris ; la sélection à parier reste un cran au-dessus."""
    titre = re.search(r"^\.sig-match\s*\{([^}]*)\}", _sans_commentaires(CSS), re.M).group(1)
    assert _taille(".sig-match") >= 14 and "var(--t1)" in titre
    assert _taille(".sig-team") > _taille(".sig-match")


def test_le_mouvement_reste_sobre():
    css = _sans_commentaires(CSS)
    assert "transition: all" not in css
    assert "step-end" not in css, "clignotement tout-ou-rien : une pulsation douce à la place"
    assert "prefers-reduced-motion" in css


def test_la_fiche_s_anime_sans_que_le_js_change():
    """softReload lit `modal.style.display === 'block'` pour ne pas recharger
    la page fiche ouverte : l'entrée animée passe par une animation CSS, le
    JS continue de poser `display`."""
    index = GABARITS["index.html"]
    assert "getElementById('modal').style.display='block'" in index
    assert "getElementById('modal').style.display==='block'" in index
    assert re.search(r"#modal\s*\{[^}]*animation:\s*fiche-in", CSS)
