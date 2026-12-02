# data.py = le "cerveau" du projet : téléchargement des prix, calcul des rendements, graphique interactif
# et mise en page commune à toutes les pages d'actifs (Commodities, FX, Rates...).

# "math" : fonctions mathématiques de base (ici : le logarithme népérien, math.log).
import math

# altair : librairie pour dessiner des graphiques (on la renomme "alt").
import altair as alt
# pandas : librairie des tableaux de données ("pd" par convention).
import pandas as pd
# streamlit : transforme le Python en site web ("st" par convention).
import streamlit as st
# yfinance : télécharge les prix depuis Yahoo Finance ("yf" par convention).
import yfinance as yf
# Barre de recherche avec suggestions (autocomplétion) pour Streamlit.
from streamlit_searchbox import st_searchbox

import commodity_catalog as cat  # catalogue élargi : bourses chinoises, Banque mondiale, contrats Yahoo supplémentaires


# Cache d'une heure : si on redemande le même actif dans l'heure, Streamlit réutilise le résultat au lieu de retélécharger.
@st.cache_data(ttl=3600)
# Fonction qui renvoie l'historique des prix de clôture d'un actif ("ticker" = son symbole, ex : "AAPL").
# "-> pd.Series" indique qu'elle renvoie une série pandas (une colonne de valeurs indexée par des dates).
def load_closes(ticker: str) -> pd.Series:
    # Les symboles à préfixe ("CN:" bourses chinoises, "WB:" Banque mondiale) viennent du catalogue élargi, pas de Yahoo.
    special = cat.load_special(ticker)
    if special is not None:
        return special.dropna()
    # Télécharge tout l'historique ("max") ; auto_adjust=True corrige les prix des dividendes/splits ; progress=False cache la barre de progression.
    data = yf.download(ticker, period="max", auto_adjust=True, progress=False)
    # Si le tableau est vide, le symbole n'existe pas ou Yahoo n'a rien renvoyé.
    if data.empty:
        # "raise" déclenche une erreur volontaire avec un message clair (le f devant les guillemets permet d'insérer {ticker}).
        raise ValueError(f"No price data returned for {ticker}.")

    # On garde uniquement la colonne des prix de clôture ("Close").
    close = data["Close"]
    # Selon la version de yfinance, "Close" peut être un tableau à plusieurs colonnes au lieu d'une seule.
    if isinstance(close, pd.DataFrame):
        # Dans ce cas on prend la première colonne (iloc[:, 0] = toutes les lignes, colonne n°0).
        close = close.iloc[:, 0]
    # On supprime les jours sans prix (valeurs manquantes) puis on renvoie la série.
    return close.dropna()


# Dictionnaire des périodes proposées pour le graphique : {nom du bouton : durée à remonter dans le passé}.
CHART_WINDOWS = {
    # 1 mois en arrière.
    "1M": {"months": 1},
    # 3 mois.
    "3M": {"months": 3},
    # 6 mois.
    "6M": {"months": 6},
    # YTD = "Year To Date" = depuis le 1er janvier ; None car la durée dépend de la date du jour (calculée plus bas).
    "YTD": None,
    # 1 an.
    "1Y": {"years": 1},
    # 5 ans.
    "5Y": {"years": 5},
    # Tout l'historique ; None car il n'y a pas de limite.
    "Max": None,
}


# Fonction qui découpe la série de prix pour ne garder que la période choisie.
def window_closes(closes: pd.Series, window: str) -> pd.Series:
    # "Max" : on garde tout, rien à découper.
    if window == "Max":
        return closes
    # Date du dernier prix disponible (l'index de la série contient les dates ; [-1] = le dernier).
    end = closes.index[-1]
    # Cas "YTD" : le début est le 1er janvier de l'année du dernier prix.
    if window == "YTD":
        # tz=end.tz garde le même fuseau horaire que les données (sinon pandas refuse de comparer les dates).
        start = pd.Timestamp(year=end.year, month=1, day=1, tz=end.tz)
    # Cas des autres périodes (1M, 3M, 6M, 1Y, 5Y).
    else:
        # On recule dans le temps : ** "déballe" le dictionnaire, ex : {"months": 3} devient months=3.
        start = end - pd.DateOffset(**CHART_WINDOWS[window])
    # ".loc[start:]" = toutes les lignes à partir de la date de début.
    return closes.loc[start:]


# ---------------------------------------------------------------------------
# DEVISES : afficher un cours en dollars (USD) ou en euros (EUR).
# Convertir un cours, c'est le multiplier, JOUR PAR JOUR, par le taux de change du jour. Les rendements calculés ensuite
# incluent donc l'effet de change (le pétrole peut monter en dollars et baisser en euros si le dollar chute).
# ---------------------------------------------------------------------------
# Ces séries ne sont pas des prix en monnaie : des rendements d'emprunts d'État (en %) et l'indice de volatilité VIX.
NOT_A_PRICE = {"^TNX", "^FVX", "^IRX", "^TYX", "^VIX"}
CURRENCY_CHOICES = ["As quoted", "USD", "EUR"]


# Un actif a-t-il un cours exprimé dans une monnaie ? Non pour les paires de devises ("EURUSD=X") ni pour les taux et le VIX.
def is_price_series(ticker: str) -> bool:
    meta = cat.asset_meta(ticker)
    if meta:  # catalogue : un indice (points de fret, indice de prix) n'est pas un prix en monnaie
        return meta["money"]
    return not ticker.endswith("=X") and ticker not in NOT_A_PRICE


# Monnaie dans laquelle Yahoo cote l'actif, mise en cache 1 jour. Renvoie (code monnaie, facteur) : le facteur vaut 0.01
# pour les actions britanniques cotées en pence ("GBp"), 1 sinon.
@st.cache_data(ttl=86400)
def native_currency(ticker: str) -> tuple[str, float]:
    # Les actifs du catalogue savent déjà leur monnaie (yuans, dollars, cents...).
    meta = cat.asset_meta(ticker)
    if meta:
        return meta["currency"], meta["scale"]
    try:
        currency = str(yf.Ticker(ticker).fast_info["currency"])
    except Exception:
        return "USD", 1.0  # en cas de doute on suppose des dollars
    return ("GBP", 0.01) if currency == "GBp" else (currency.upper(), 1.0)


# Combien de dollars vaut 1 unité de la monnaie "cur", chaque jour. None pour l'USD (c'est 1 tout le temps).
@st.cache_data(ttl=3600)
def usd_per_unit(cur: str) -> pd.Series | None:
    if cur == "USD":
        return None
    # Yahoo cote "EURUSD=X" (dollars pour 1 euro) mais "JPY=X" (yens pour 1 dollar) : on essaie les deux sens.
    for fx_ticker, inverted in ((f"{cur}USD=X", False), (f"USD{cur}=X", True)):
        try:
            rate = load_closes(fx_ticker)
        except Exception:
            continue
        return 1 / rate if inverted else rate
    raise ValueError(f"No exchange rate found for {cur}")


# Convertit une série de prix de la monnaie "native" vers la monnaie "target" ("USD" ou "EUR").
def convert_currency(closes: pd.Series, native: str, scale: float, target: str) -> pd.Series:
    closes = closes * scale
    if native == target:
        return closes
    days = closes.index.tz_localize(None).normalize() if closes.index.tz is not None else closes.index.normalize()

    # Taux (en dollars) aligné sur les dates de la série : le week-end ou un jour férié, on garde le dernier taux connu.
    def daily_rate(cur: str):
        series = usd_per_unit(cur)
        if series is None:
            return 1.0
        series = series.copy()
        series.index = series.index.tz_localize(None).normalize() if series.index.tz is not None else series.index.normalize()
        series = series[~series.index.duplicated(keep="last")].sort_index()
        return series.reindex(series.index.union(days)).ffill().bfill().reindex(days).to_numpy()

    return closes * (daily_rate(native) / daily_rate(target))


# Calcule un rendement entre deux prix. Si log=True : rendement logarithmique, sinon rendement simple.
# "float | None" = renvoie soit un nombre décimal, soit None (rien).
def period_return(start_price: float, end_price: float, log: bool = False) -> float | None:
    # Les triples guillemets ci-dessous forment une "docstring" : une description de la fonction.
    """Simple return P1/P0 - 1, or log return ln(P1/P0). None if undefined."""
    # Si le prix de départ est 0, on ne peut pas diviser : le rendement n'est pas défini.
    if start_price == 0:
        return None
    # Rapport entre le prix final et le prix initial (ex : 1.10 si le prix a monté de 10 %).
    ratio = end_price / start_price
    # Si on veut le rendement logarithmique...
    if log:
        # ...on renvoie ln(ratio) ; le logarithme n'existe que pour un nombre > 0, sinon None.
        return math.log(ratio) if ratio > 0 else None
    # Sinon rendement simple : ratio - 1 (ex : 1.10 - 1 = 0.10, soit +10 %).
    return ratio - 1


# Calcule, pour chaque date d'une série, le rendement cumulé depuis un prix de base (en %). Sert aux graphiques de comparaison.
def _return_series(closes: pd.Series, base_price: float, log: bool) -> pd.Series:
    # Rapport entre chaque prix et le prix de base (opération appliquée à toute la série d'un coup).
    ratio = closes / base_price
    # Si log : on applique math.log à chaque valeur (.map), sinon ratio - 1 ; puis on multiplie par 100 pour avoir des %.
    return (ratio.map(math.log) if log else ratio - 1) * 100


# Calcule le rendement sur une période qui remonte jusqu'à maintenant (ex : 1 mois, 1 an).
# **offset_kwargs récupère les arguments nommés (ex : months=1) sous forme de dictionnaire.
def trailing_return(
    closes: pd.Series, log: bool = False, **offset_kwargs
) -> float | None:
    # Date du dernier prix disponible.
    end = closes.index[-1]
    # Date de départ = date de fin moins la durée demandée (ex : 1 mois).
    lookback = end - pd.DateOffset(**offset_kwargs)
    # Tous les prix jusqu'à cette date de départ (inclus).
    prior = closes.loc[:lookback]
    # S'il n'y a aucun prix avant cette date (historique trop court), le rendement est impossible à calculer.
    if prior.empty:
        return None
    # On prend le dernier prix connu avant la date de départ et le dernier prix actuel, puis on calcule le rendement.
    return period_return(float(prior.iloc[-1]), float(closes.iloc[-1]), log)


# Transforme un rendement (ex : 0.1234) en texte lisible (ex : "12.34%").
def format_pct(value: float | None) -> str:
    # Pas de valeur -> "n/a" (non disponible).
    if value is None:
        return "n/a"
    # On multiplie par 100 et on garde 2 décimales (:.2f), puis on ajoute le signe %.
    return f"{value * 100:.2f}%"


# Couleur bleue de la deuxième courbe quand on compare deux actifs (la première est rouge).
COMPARE_COLOR = "#5DADE2"
# Nombre maximum de points envoyés au graphique par courbe (au-delà, on en retire pour que le survol soit fluide).
MAX_CHART_POINTS = 1200


# Réduit le nombre de lignes d'un tableau en n'en gardant qu'une sur "step".
def _downsample(frame: pd.DataFrame) -> pd.DataFrame:
    # Docstring : "Réduire une série longue à environ MAX_CHART_POINTS lignes, en gardant toujours la dernière."
    """Thin a long series to ~MAX_CHART_POINTS rows, always keeping the last one."""
    # Astuce de calcul : -(-a // b) est une division arrondie vers le HAUT (ex : 2500 / 1200 -> 3).
    step = -(-len(frame) // MAX_CHART_POINTS)
    # Si on n'a pas dépassé la limite, on ne touche à rien.
    if step <= 1:
        return frame
    # Liste des numéros de lignes à garder : 0, step, 2*step, ...
    idx = list(range(0, len(frame), step))
    # Si la toute dernière ligne n'est pas incluse (c'est le prix le plus récent, important)...
    if idx[-1] != len(frame) - 1:
        # ...on l'ajoute à la liste.
        idx.append(len(frame) - 1)
    # iloc = sélection par numéros de lignes : on renvoie uniquement les lignes choisies.
    return frame.iloc[idx]


# Fonction principale du graphique. Paramètres : prix de l'actif, son symbole, son nom, et (optionnel) un 2e actif à comparer.
# Calcule la plage verticale d'une courbe : du plus bas au plus haut, avec 5 % de marge de chaque côté.
# On ne force PAS le zéro : un cours qui passe de 2 400 à 2 700 doit remplir le graphique, sinon la variation paraît minuscule.
def _adaptive_domain(values: pd.Series, pad: float = 0.05) -> list[float]:
    low, high = float(values.min()), float(values.max())
    span = high - low
    if span == 0:  # courbe parfaitement plate : on invente une petite plage pour éviter une division par zéro
        span = abs(high) * 0.02 or 1.0
    return [low - span * pad, high + span * pad]


def render_interactive_chart(
    closes: pd.Series,
    ticker: str,
    name: str,
    compare_closes: pd.Series | None = None,
    compare_name: str | None = None,
    log_returns: bool = False,
    unit: str | None = None,
    compare_unit: str | None = None,
) -> None:
    # Monnaie de chaque courbe, affichée dans le titre de l'axe vertical (ex : "Close (EUR)").
    units = [unit, compare_unit]
    # Nom du type de rendement, utilisé dans les titres : "Log return" ou "Simple return".
    kind = "Log return" if log_returns else "Simple return"
    # Mode comparaison actif seulement si un 2e actif existe ET que les deux séries ont au moins 2 points.
    is_compare = (
        compare_closes is not None
        and len(compare_closes) >= 2
        and len(closes) >= 2
    )

    # Transforme la série de prix en tableau à 2 colonnes : "Date" et "Close" (prix de clôture).
    df = closes.rename("Close").rename_axis("Date").reset_index()
    # Deux échelles verticales (gauche pour la 1re courbe, droite pour la 2e) : seulement en comparaison de valeurs brutes,
    # car deux actifs n'ont pas la même unité. En "% change" les deux courbes partagent la même échelle.
    dual_axis = False

    # ----- Préparation des données du graphique : 2 cas, avec ou sans comparaison -----
    if is_compare:
        # Bouton à 2 choix : valeurs brutes ou % de variation. Le résultat est comparé à "Raw values" -> True/False.
        raw_values = st.segmented_control(
            # Titre du bouton.
            "Compare view",
            # Les deux choix proposés.
            ["Raw values", "% change"],
            # Choix sélectionné au départ.
            default="Raw values",
            # required=True : on ne peut pas "désélectionner" tous les choix.
            required=True,
            # Identifiant unique du bouton (obligatoire quand plusieurs boutons du même type existent).
            key=f"compare_view_{ticker}",
        ) == "Raw values"

        # Même transformation en tableau Date/Close pour le 2e actif.
        cdf = compare_closes.rename("Close").rename_axis("Date").reset_index()

        # Cas "valeurs brutes" : on trace les prix tels quels.
        if raw_values:
            # Colonne "Value" = prix de l'actif principal.
            df["Value"] = df["Close"]
            # Colonne "Value" = prix de l'actif comparé.
            cdf["Value"] = cdf["Close"]
            # Valeurs brutes de deux actifs : chacun a sa propre échelle verticale.
            dual_axis = True
            # Titre de l'axe vertical.
            y_title = "Level"
            # Petite fonction (lambda) qui formate un nombre avec séparateur de milliers et 2 décimales. "noqa" = consigne pour l'outil de style.
            value_fmt = lambda v: f"{v:,.2f}"  # noqa: E731
        # Cas "% change" : on trace le rendement cumulé depuis le début de la période.
        else:
            # Premier prix de la période pour l'actif principal : c'est la base (0 %).
            base_price = float(closes.iloc[0])
            # Premier prix de la période pour l'actif comparé.
            compare_base_price = float(compare_closes.iloc[0])
            # Rendement cumulé (simple ou log) de l'actif principal.
            df["Value"] = _return_series(df["Close"], base_price, log_returns)
            # Rendement cumulé de l'actif comparé.
            cdf["Value"] = _return_series(cdf["Close"], compare_base_price, log_returns)
            # Titre de l'axe vertical, ex : "Log return since start of range (%)".
            y_title = f"{kind} since start of range (%)"
            # Formatage des valeurs affichées au survol : signe obligatoire (+/-) et symbole %.
            value_fmt = lambda v: f"{v:+.2f}%"  # noqa: E731

        # Colonne "Series" : sert à distinguer les deux courbes (couleur, légende).
        df["Series"] = name
        # Même chose pour l'actif comparé.
        cdf["Series"] = compare_name
        # On empile les deux tableaux l'un sous l'autre (format "long") avec seulement les 3 colonnes utiles.
        long = pd.concat(
            [df[["Date", "Value", "Series"]], cdf[["Date", "Value", "Series"]]],
            # ignore_index=True : on renumérote proprement les lignes du tableau final.
            ignore_index=True,
        )
        # Les noms des deux courbes.
        series_names = [name, compare_name]
        # Leurs couleurs : rouge pour la 1re, bleu pour la 2e.
        series_colors = ["#E63946", COMPARE_COLOR]
    # Cas sans comparaison : une seule courbe.
    else:
        # La valeur tracée est simplement le prix de clôture.
        df["Value"] = df["Close"]
        # Nom de la courbe.
        df["Series"] = name
        # On garde seulement les 3 colonnes utiles.
        long = df[["Date", "Value", "Series"]]
        # Titre de l'axe vertical.
        y_title = f"Close ({unit})" if unit else "Close"
        # Formatage des valeurs au survol.
        value_fmt = lambda v: f"{v:,.2f}"  # noqa: E731
        # Une seule série, en rouge.
        series_names = [name]
        series_colors = ["#E63946"]

    # Les 2 lignes de commentaire ci-dessous sont celles de l'auteur : on limite le nombre de points envoyés au navigateur
    # pour la fluidité ; les métriques de sélection plus bas utilisent encore les données complètes.
    # Smoothness: cap the number of points actually sent to the browser. The
    # brush metrics below still use the full-resolution data.
    # On découpe le tableau par courbe (groupby), on réduit chacune (_downsample), puis on les recolle ensemble.
    long = pd.concat(
        [_downsample(g) for _, g in long.groupby("Series", sort=False)],
        ignore_index=True,
    )

    # Les 2 lignes de commentaire ci-dessous sont celles de l'auteur : une ligne par date (dates des deux courbes réunies,
    # valeurs manquantes complétées par la dernière valeur connue) pour que le survol s'accroche à une seule position.
    # One row per date (union of both series, forward-filled) so the hover
    # snaps to one x position and shows every series' value at that date.
    # Tableau "large" : une ligne par date, une colonne par courbe (comme un tableau Excel).
    wide = (
        # pivot_table transforme le format long en format large.
        long.pivot_table(index="Date", columns="Series", values="Value")
        # Trie par date croissante.
        .sort_index()
        # ffill = "forward fill" : une case vide reprend la dernière valeur connue au-dessus.
        .ffill()
        # Supprime les lignes encore incomplètes (au tout début, avant que les deux courbes existent).
        .dropna()
    )
    # Tableau qui ne contient que la colonne des dates.
    wide_dates = wide.reset_index()[["Date"]]
    # Retour au format long, mais avec les dates complétées : sert à afficher points et textes au survol.
    hover_long = wide.reset_index().melt(
        # id_vars : la colonne à garder fixe ; les autres colonnes sont "fondues" en lignes.
        id_vars="Date", var_name="Series", value_name="Value"
    )
    # Texte affiché au survol, ex : "Nov 18, 2026  ·  Bitcoin  ·  63,878.41".
    hover_long["Label"] = (
        # Date formatée (%b = mois abrégé, %d = jour, %Y = année).
        hover_long["Date"].dt.strftime("%b %d, %Y")
        # Séparateur.
        + "  ·  "
        # Nom de la courbe.
        + hover_long["Series"]
        # Autre séparateur.
        + "  ·  "
        # Valeur formatée avec la fonction value_fmt choisie plus haut.
        + hover_long["Value"].map(value_fmt)
    )

    # ----- Interactions : sélection à la souris -----
    # "brush" = le rectangle qu'on dessine en cliquant-glissant pour mesurer une période.
    brush = alt.selection_interval(
        # Sélection sur l'axe horizontal (x = dates) uniquement.
        encodings=["x"],
        # Nom de la sélection, retrouvé plus bas pour lire la zone choisie.
        name="brush",
        # Apparence du rectangle : fond rouge très transparent, bordure rouge.
        mark=alt.BrushConfig(
            fill="#E63946",
            fillOpacity=0.12,
            stroke="#E63946",
            strokeOpacity=0.5,
            strokeWidth=1,
        ),
    )
    # "hover" = le point le plus proche de la souris quand on la déplace sur le graphique.
    hover = alt.selection_point(
        # La sélection porte sur la date ; nearest=True = on prend la date la plus proche ; on="pointermove" = à chaque mouvement de souris.
        # empty=False : tant que la souris n'est pas sur le graphique, rien n'est sélectionné (donc rien affiché).
        fields=["Date"], nearest=True, on="pointermove", empty=False, name="hover"
    )

    # ----- Construction des "couches" du graphique (elles seront superposées) -----
    # Couche de base : un graphique avec les dates sur l'axe horizontal, réutilisé pour deux couches ci-dessous.
    base = alt.Chart(wide_dates).encode(x=alt.X("Date:T", title=None))
    # Plages verticales ajustées aux données. Deux échelles séparées si dual_axis, sinon une seule plage pour toutes les courbes.
    shared_domain = _adaptive_domain(long["Value"])
    domains = {s: (_adaptive_domain(long.loc[long["Series"] == s, "Value"]) if dual_axis else shared_domain) for s in series_names}

    def y_scale(series: str) -> alt.Scale:
        # zero=False + nice=False : on respecte exactement la plage calculée (aucun retour automatique vers 0).
        return alt.Scale(domain=domains[series], zero=False, nice=False)

    # Couche 1 : une courbe PAR série (mark_line), avec sa couleur fixe et sa propre échelle verticale.
    lines = []
    for i, s in enumerate(series_names):
        # Où dessiner l'axe : à gauche pour la 1re courbe, à droite pour la 2e (seulement en mode dual_axis).
        if i == 0 or dual_axis:
            axis = alt.Axis(
                # En mode dual_axis, le titre de chaque axe est le nom de l'actif, écrit dans la couleur de sa courbe.
                title=(f"{s} ({units[i]})" if units[i] else s) if dual_axis else y_title,
                orient="left" if i == 0 else "right",
                titleColor=series_colors[i] if dual_axis else alt.Undefined,
            )
        else:
            axis = None  # en échelle partagée, un seul axe suffit
        lines.append(
            alt.Chart(long[long["Series"] == s])
            .mark_line(color=series_colors[i])
            .encode(x=alt.X("Date:T", title=None), y=alt.Y("Value:Q", scale=y_scale(s), axis=axis))
        )
    # Couche 2 : points invisibles (opacity=0) qui servent uniquement à capter la souris et le rectangle de sélection.
    selectors = (
        # Un point invisible par date.
        base.mark_point(opacity=0)
        # tooltip=None : on désactive l'infobulle par défaut.
        .encode(tooltip=alt.value(None))
        # On attache à cette couche les deux interactions (survol + sélection).
        .add_params(hover, brush)
    )
    # Couche 3 : la barre verticale grise qui suit la souris (visible seulement pour la date survolée grâce au filtre).
    rule = base.mark_rule(color="#555555").transform_filter(hover)
    # Couche 4 : un gros point par série, sur la courbe, à la date survolée (même échelle que la courbe correspondante).
    points = [
        alt.Chart(hover_long[hover_long["Series"] == s])
        .mark_point(size=65, filled=True, color=series_colors[i], opacity=1)
        .encode(x="Date:T", y=alt.Y("Value:Q", scale=y_scale(s), axis=None))
        .transform_filter(hover)
        for i, s in enumerate(series_names)
    ]

    # Les 2 lignes de commentaire ci-dessous sont celles de l'auteur : le texte du survol est dans une bande AU-DESSUS
    # du graphique (une ligne fixe par courbe), donc il ne peut jamais recouvrir une courbe.
    # Hover readout lives in a strip ABOVE the plot area (fixed pixel row per
    # series), so it can never sit on top of a curve.
    # Nombre de courbes (1 ou 2).
    n_series = len(series_names)
    # Couches 5+ : une couche de texte par courbe ("compréhension de liste" = boucle écrite en une expression).
    labels = [
        # Données de cette courbe seulement (filtre sur le nom de la série).
        alt.Chart(hover_long[hover_long["Series"] == s])
        # Texte aligné à gauche, centré verticalement, en gras taille 13.
        .mark_text(align="left", baseline="middle", fontSize=13, fontWeight="bold")
        .encode(
            # Position horizontale fixe : tout à gauche du graphique (0 pixel).
            x=alt.value(0),
            # Position verticale fixe : en pixels négatifs = au-dessus de la zone du graphique ; chaque courbe a sa propre ligne.
            y=alt.value(-12 - 18 * (n_series - 1 - i)),
            # Le texte à écrire = la colonne "Label" calculée plus haut.
            text="Label:N",
            # Couleur du texte = couleur de la courbe.
            color=alt.value(series_colors[i]),
        )
        # N'afficher le texte que pour la date survolée.
        .transform_filter(hover)
        # enumerate donne à la fois le numéro (i) et le nom (s) de chaque courbe.
        for i, s in enumerate(series_names)
    ]

    # On superpose toutes les couches. Le "*" devant labels "déballe" la liste en arguments séparés.
    chart = alt.layer(*lines, selectors, rule, *points, *labels).resolve_scale(y="independent").properties(
        # Hauteur de 380 pixels ; padding = marge autour du graphique (en haut : de la place pour la bande de texte).
        height=380, padding={"top": 18 * n_series + 8, "left": 5, "right": 5, "bottom": 5}
    )

    # Légende : un point de couleur + le nom de chaque courbe, avec l'axe qui lui correspond en mode deux échelles.
    if len(series_names) > 1:
        sides = ["left axis", "right axis"] if dual_axis else ["", ""]
        st.markdown(
            "".join(
                f'<span style="display:inline-flex;align-items:center;gap:.45rem;margin-right:1.2rem;font-size:.9rem">'
                f'<span style="width:.7rem;height:.7rem;border-radius:50%;background:{series_colors[i]};display:inline-block"></span>'
                f'{s}{f" ({sides[i]})" if sides[i] else ""}</span>'
                for i, s in enumerate(series_names)
            ),
            unsafe_allow_html=True,
        )

    # Affiche le graphique dans la page. La valeur renvoyée ("state") contient la sélection faite à la souris.
    state = st.altair_chart(
        chart,
        # on_select="rerun" : quand l'utilisateur sélectionne une zone, la page se réexécute pour calculer les métriques.
        on_select="rerun",
        # Seul le rectangle (brush) déclenche une réexécution ; le simple survol reste fluide car il est géré dans le navigateur.
        selection_mode="brush",
        # Identifiant unique du graphique.
        key=f"chart_{ticker}",
        # Le graphique occupe toute la largeur.
        width="stretch",
    )

    # Récupère les dates de début et de fin du rectangle (en millisecondes) s'il existe, sinon None.
    date_range = state.selection.get("brush", {}).get("Date") if state else None
    # Si rien n'est sélectionné (ou sélection incomplète)...
    if not date_range or len(date_range) != 2:
        # ...on affiche une consigne d'utilisation...
        st.caption(
            "Click and drag on the chart to measure the % and nominal change "
            "over a custom range."
        )
        # ...et on arrête la fonction ici (return = sortir).
        return

    # Convertit les millisecondes en vraies dates : début de la sélection.
    start = pd.to_datetime(date_range[0], unit="ms")
    # Fin de la sélection.
    end = pd.to_datetime(date_range[1], unit="ms")
    # Garde les lignes du tableau complet dont la date est dans la sélection ("&" = ET logique).
    window = df[(df["Date"] >= start) & (df["Date"] <= end)]
    # Il faut au moins 2 points pour mesurer une variation.
    if len(window) < 2:
        st.caption("Drag across a wider range to select at least two data points.")
        return

    # Affiche la période sélectionnée, ex : "2026-01-05 → 2026-03-20".
    st.caption(
        f"Selected range: {window['Date'].iloc[0]:%Y-%m-%d} → "
        f"{window['Date'].iloc[-1]:%Y-%m-%d}"
    )

    # Fonction interne (définie dans une autre fonction) : affiche les métriques d'une courbe sur la zone sélectionnée.
    def _range_metrics(series: pd.Series, label: str) -> None:
        # Prix de cette courbe dont la date est dans la zone sélectionnée.
        w = series[(series.index >= start) & (series.index <= end)]
        # Pas assez de points : on ne montre rien.
        if len(w) < 2:
            return
        # Premier et dernier prix de la zone (conversion en nombres décimaux).
        start_price, end_price = float(w.iloc[0]), float(w.iloc[-1])
        # Variation en valeur (prix final moins prix initial).
        nominal = end_price - start_price
        # Rendement (simple ou log selon le bouton) sur la zone.
        pct = period_return(start_price, end_price, log_returns)
        # Deux colonnes côte à côte pour les deux métriques.
        c1, c2 = st.columns(2)
        # Colonne 1 : variation en valeur, avec signe et séparateur de milliers.
        c1.metric(f"{label} — Nominal change", f"{nominal:+,.2f}")
        # Colonne 2 : rendement en % (ou "n/a" s'il n'est pas défini).
        c2.metric(f"{label} — {kind}", "n/a" if pct is None else f"{pct * 100:+.2f}%")

    # En mode comparaison : métriques pour chaque actif.
    if is_compare:
        _range_metrics(closes, name)
        _range_metrics(compare_closes, compare_name)
    # Sinon : métriques pour l'actif unique.
    else:
        # Premier prix de la zone sélectionnée.
        start_price = float(window["Close"].iloc[0])
        # Dernier prix de la zone sélectionnée.
        end_price = float(window["Close"].iloc[-1])
        # Variation en valeur.
        nominal = end_price - start_price
        # Rendement sur la zone.
        pct = period_return(start_price, end_price, log_returns)
        # Deux colonnes pour les deux métriques.
        c1, c2 = st.columns(2)
        # Variation en valeur.
        c1.metric("Nominal change", f"{nominal:+,.2f}")
        # Rendement en %.
        c2.metric(kind, "n/a" if pct is None else f"{pct * 100:+.2f}%")


# Cache de 10 minutes : une même recherche n'appelle pas Yahoo plusieurs fois.
@st.cache_data(ttl=600)
# Cherche des actifs sur Yahoo Finance à partir du texte tapé. Renvoie une liste de dictionnaires.
def search_symbols(query: str) -> list[dict[str, str]]:
    # La recherche peut échouer (pas d'internet...), donc on protège avec try.
    try:
        # Lance la recherche Yahoo (15 résultats maximum) et récupère la liste "quotes".
        results = yf.Search(query, max_results=15).quotes
    # En cas d'erreur...
    except Exception:
        # ...on renvoie une liste vide.
        return []

    # Liste qui contiendra les résultats nettoyés.
    matches = []
    # Pour chaque résultat brut de Yahoo...
    for r in results:
        # ...on lit son symbole (ex : "AAPL").
        symbol = r.get("symbol")
        # Sans symbole, le résultat est inutilisable.
        if not symbol:
            # "continue" = passer directement au résultat suivant.
            continue
        # Nom : on prend le nom long s'il existe ("or" passe à la valeur suivante si la précédente est vide), sinon le nom court, sinon le symbole.
        name = r.get("longname") or r.get("shortname") or symbol
        # On ajoute un dictionnaire propre pour ce résultat.
        matches.append(
            {
                # Symbole boursier.
                "symbol": symbol,
                # Nom lisible.
                "name": name,
                # Type technique (EQUITY, ETF, CURRENCY...) utilisé pour filtrer.
                "quote_type": r.get("quoteType", ""),
                # Type lisible ; sinon on retombe sur le type technique.
                "type": r.get("typeDisp", r.get("quoteType", "")),
                # Place de cotation (ex : NASDAQ).
                "exchange": r.get("exchDisp", r.get("exchange", "")),
            }
        )
    # Renvoie la liste des résultats.
    return matches


# Fabrique (et renvoie) la fonction de recherche utilisée par la barre de recherche. quote_types = types d'actifs autorisés.
# Cette technique (fonction qui renvoie une fonction) s'appelle une "fermeture" : la fonction interne se souvient de quote_types.
def _make_search_function(quote_types: set[str] | None, catalog: dict | None = None):
    # La fonction interne reçoit le texte tapé et renvoie des suggestions : (texte affiché, valeurs associées).
    def _search(query: str) -> list[tuple[str, tuple[str, str, str]]]:
        # Si rien n'est tapé, aucune suggestion.
        if not query:
            return []
        # D'abord les résultats du catalogue (caoutchouc, PET, silicium, engrais...), puis ceux de Yahoo.
        local = cat.search_catalog(query, catalog, limit=10) if catalog else []
        # Résultats Yahoo pour ce texte.
        matches = search_symbols(query)
        # Si une liste de types est imposée, on filtre (ex : uniquement les devises sur la page FX).
        if quote_types:
            matches = [m for m in matches if m["quote_type"] in quote_types]
        # On renvoie au maximum 8 suggestions Yahoo ([:8]) après celles du catalogue.
        return local + [
            (
                # Texte visible dans la liste déroulante.
                f"{m['symbol']} — {m['name']} ({m['type']}, {m['exchange']})",
                # Valeurs renvoyées quand on choisit cette suggestion : (symbole, nom, description).
                (m["symbol"], m["name"], f"{m['type']} · {m['exchange']} ({m['symbol']})"),
            )
            for m in matches[:8]
        ]

    # La fabrique renvoie la fonction interne (sans l'exécuter).
    return _search


# Affiche une page complète : titre, barre de recherche d'actif, puis les métriques et le graphique.
def render_monitor_with_selector(
    title: str,
    options: dict[str, tuple[str, str]],
    key: str,
    quote_types: set[str] | None = None,
    groups: dict[str, dict[str, tuple[str, str]]] | None = None,
) -> None:
    # Grand titre de la page (ex : "Commodities").
    st.title(title)

    # ----- Cas 1 : page avec un catalogue élargi (Commodities) : menus "groupe" puis "matière", plus une recherche libre -----
    if groups:
        # Menu 1 : le groupe (Energy, Metals, Rubber...).
        group = st.selectbox("Browse by group", list(groups), key=f"{key}_group")
        shown_options = groups[group]
        # Menu 2 : la matière, parmi celles du groupe. La clé contient le groupe : changer de groupe repart du premier élément.
        pick = st.selectbox("Commodity", list(shown_options), key=f"{key}_item_{group}")
        ticker, description = shown_options[pick]
        name = pick

        # Recherche libre sur tout le catalogue + Yahoo. Pour la vider on change sa clé (même astuce que pour la comparaison).
        search_nonce_key = f"{key}_search_nonce"
        search_nonce = st.session_state.get(search_nonce_key, 0)
        found = st_searchbox(
            _make_search_function(quote_types, {g: items for g, items in groups.items() if g != "Featured"}),
            placeholder="Rubber, PET, silicon, urea... or any Yahoo Finance symbol",
            label="Or search any asset",
            default=None,
            key=f"{key}_search_{search_nonce}",
        )
        if found:  # un résultat de recherche prend la place du choix des menus
            ticker, name, description = found
            if st.button("✕ Back to the list", key=f"{key}_search_clear"):
                st.session_state[search_nonce_key] = search_nonce + 1
                st.rerun()
        render_monitor(ticker, name, description, options=shown_options)
        return

    # ----- Cas 2 : les autres pages (FX, Rates...) : une simple barre de recherche -----
    # Premier actif de la liste = actif affiché par défaut. next(iter(...)) prend le premier élément du dictionnaire,
    # et on le "déballe" en nom + (symbole, description).
    default_name, (default_ticker, default_blurb) = next(iter(options.items()))
    # Suggestions affichées avant même de taper quelque chose : tous les actifs de la page.
    default_options = [
        (f"{name} ({ticker})", (ticker, name, blurb))
        for name, (ticker, blurb) in options.items()
    ]

    # Barre de recherche : renvoie les 3 valeurs de l'actif choisi (symbole, nom, description).
    ticker, name, description = st_searchbox(
        # Fonction appelée à chaque frappe pour proposer des suggestions Yahoo.
        _make_search_function(quote_types),
        # Texte grisé dans la barre vide.
        placeholder="Search any asset on Yahoo Finance...",
        # Libellé au-dessus de la barre.
        label="Asset",
        # Valeur sélectionnée au départ.
        default=(default_ticker, default_name, default_blurb),
        # Suggestions affichées avant toute frappe.
        default_options=default_options,
        # Identifiant unique de la barre.
        key=f"{key}_searchbox",
    )

    # Affiche le reste de la page pour l'actif choisi.
    render_monitor(ticker, name, description, options=options)


def render_monitor(
    ticker: str,
    name: str,
    description: str,
    options: dict[str, tuple[str, str]] | None = None,
) -> None:
    # Titre de section : nom de l'actif.
    st.header(name)
    # Petit texte gris : description de l'actif.
    st.caption(description)

    # On tente de télécharger les prix.
    try:
        closes = load_closes(ticker)
    # Si ça échoue, "exc" contient l'erreur.
    except Exception as exc:
        # Message d'erreur rouge pour l'utilisateur.
        st.error(f"Could not download {ticker} data: {exc}")
        # Arrête l'affichage de la page ici (inutile de continuer sans données).
        st.stop()

    # Choix de la devise d'affichage (seulement pour les vrais cours : pas pour les taux, le VIX ni les paires de devises).
    native, native_scale = native_currency(ticker)
    convertible = is_price_series(ticker)
    target = None
    if convertible:
        choice = st.segmented_control(
            "Currency",
            CURRENCY_CHOICES,
            default="As quoted",
            required=True,
            key=f"currency_{ticker}",
            help=f"As quoted: {native}, as Yahoo Finance gives it. USD or EUR: every price is converted day by day with that day's "
            "exchange rate, so returns include the currency effect.",
        )
        target = None if choice == "As quoted" else choice
        if target:
            try:
                closes = convert_currency(closes, native, native_scale, target)
            except Exception as exc:
                st.warning(f"Could not convert to {target}: {exc}. Showing {native}.")
                target = None
    else:
        st.caption("Currency conversion is not offered for yields, volatility indices and currency pairs.")
    # Unité des chiffres affichés, ex : "EUR/kg", "CNY/t", "USc/bu", "USD" (None pour un taux ou un indice sans unité).
    meta = cat.asset_meta(ticker)
    per = meta["per"] if meta else ""
    if not convertible:
        shown_currency = meta["label"] if meta else None
    elif target:
        shown_currency = f"{target}{per}"
    else:
        shown_currency = meta["label"] if meta else native
    # Phrase sous le titre : nature du prix (contrat à terme ou prix spot) et rythme de mise à jour.
    if meta:
        st.caption(meta["note"])

    # Dernier prix de clôture.
    latest_price = float(closes.iloc[-1])
    # Date de ce dernier prix, écrite en texte au format AAAA-MM-JJ.
    latest_date = closes.index[-1].strftime("%Y-%m-%d")

    # Bouton "Return type" (Simple / Log). On compare le choix à "Log" : True si Log, False si Simple.
    log_returns = (
        st.segmented_control(
            # Libellé du bouton.
            "Return type",
            # Les deux choix.
            ["Simple", "Log"],
            # Choix par défaut.
            default="Simple",
            # Un choix doit toujours rester sélectionné.
            required=True,
            # Identifiant unique, propre à chaque actif.
            key=f"return_type_{ticker}",
            # Bulle d'aide affichée au survol du "?" : explique les deux formules.
            help="Simple: P_end / P_start − 1. Log: ln(P_end / P_start).",
        )
        == "Log"
    )

    # Rendements sur 1 mois, 3 mois et 1 an (months=1 etc. sont transmis à pd.DateOffset dans trailing_return).
    ret_1m = trailing_return(closes, log_returns, months=1)
    ret_3m = trailing_return(closes, log_returns, months=3)
    ret_1y = trailing_return(closes, log_returns, years=1)

    # Grosse métrique : dernier niveau. "help" affiche la date dans une bulle d'aide.
    st.metric(f"Latest level ({ticker})", f"{latest_price:,.2f}" + (f" {shown_currency}" if shown_currency else ""), help=latest_date)

    # Trois colonnes côte à côte pour les 3 rendements.
    col1, col2, col3 = st.columns(3)
    # Chaque métrique va dans sa colonne ; format_pct met la valeur en texte "xx.xx%".
    col1.metric("1-month return", format_pct(ret_1m))
    col2.metric("3-month return", format_pct(ret_3m))
    col3.metric("1-year return", format_pct(ret_1y))

    # Formule affichée sous les métriques, selon le type de rendement choisi.
    formula = "ln(P_end / P_start)" if log_returns else "P_end / P_start − 1"
    # Texte explicatif : date des données, type de rendement et formule.
    st.caption(
        f"As of {latest_date}. Showing {'log' if log_returns else 'simple'} "
        f"returns, {formula}, from the last available close on or before each "
        "lookback date."
        + (f" Prices and returns are in {target}, converted day by day (returns include the currency effect)." if target else "")
    )

    # Bouton de choix de la période du graphique (1M, 3M, ..., Max).
    window = st.segmented_control(
        # Libellé.
        "Chart range",
        # Les choix = les clés du dictionnaire CHART_WINDOWS.
        list(CHART_WINDOWS.keys()),
        # Période affichée au départ : 1 an.
        default="1Y",
        # Un choix reste toujours sélectionné.
        required=True,
        # Identifiant unique.
        key=f"window_{ticker}",
    )

    # Suggestions pour la comparaison : tous les actifs de la page SAUF l'actif affiché.
    compare_default_options = [
        (f"{opt_name} ({opt_ticker})", (opt_ticker, opt_name, opt_blurb))
        # "(options or {})" : si options vaut None, on utilise un dictionnaire vide pour éviter une erreur.
        for opt_name, (opt_ticker, opt_blurb) in (options or {}).items()
        # Condition : on exclut l'actif déjà affiché.
        if opt_ticker != ticker
    ]
    # Pour "vider" la barre de recherche on change sa clé : Streamlit crée alors une barre toute neuve, donc vide.
    nonce_key = f"compare_nonce_{ticker}"
    nonce = st.session_state.get(nonce_key, 0)
    # Barre de recherche pour choisir un actif à comparer (peut rester vide).
    compare_result = st_searchbox(
        # Recherche libre dans tous les types d'actifs (None = pas de filtre).
        _make_search_function(None),
        # Texte grisé.
        placeholder="Add an asset to compare (optional)...",
        # Libellé.
        label="Compare with",
        # Aucun actif de comparaison au départ.
        default=None,
        # Suggestions affichées avant toute frappe.
        default_options=compare_default_options,
        # Identifiant unique (change quand on retire la comparaison, voir plus haut).
        key=f"compare_{ticker}_{nonce}",
    )
    # Bouton pour retirer la comparaison : visible seulement quand un actif de comparaison est choisi.
    if compare_result and st.button("✕ Remove comparison", key=f"compare_clear_{ticker}"):
        st.session_state[nonce_key] = nonce + 1  # nouvelle clé -> barre vide au prochain affichage
        st.rerun()  # réexécute la page tout de suite
    # Valeurs par défaut : pas de comparaison.
    compare_ticker, compare_name = (None, None)
    # Si l'utilisateur a choisi un actif...
    if compare_result:
        # ...on récupère son symbole et son nom ("_" = valeur ignorée : la description).
        compare_ticker, compare_name, _ = compare_result

    # Par défaut : pas de données de comparaison.
    compare_closes = None
    compare_unit = None
    # Cas 1 : l'utilisateur a choisi le même actif que celui affiché.
    if compare_ticker and compare_ticker == ticker:
        st.caption("Pick a different asset to compare against.")
    # Cas 2 : un autre actif est choisi.
    elif compare_ticker:
        # On tente de télécharger ses prix.
        try:
            # Prix de l'actif comparé, convertis dans la même devise si c'est un vrai cours, puis découpés sur la même période.
            compare_all = load_closes(compare_ticker)
            compare_meta = cat.asset_meta(compare_ticker)
            if is_price_series(compare_ticker):
                compare_native, compare_scale = native_currency(compare_ticker)
                if target:
                    compare_all = convert_currency(compare_all, compare_native, compare_scale, target)
                    compare_unit = f"{target}{compare_meta['per'] if compare_meta else ''}"
                else:
                    compare_unit = compare_meta["label"] if compare_meta else compare_native
            elif target:
                compare_unit = compare_meta["label"] if compare_meta else None
                st.caption(f"{compare_name} is not a price (yield, volatility or currency pair), so it is not converted to {target}.")
            compare_closes = window_closes(compare_all, window)
        # En cas d'échec...
        except Exception as exc:
            # ...avertissement orange (pas bloquant : le graphique s'affiche quand même, sans comparaison).
            st.warning(f"Could not load comparison data for {compare_ticker}: {exc}")

    # Dernière étape : on dessine le graphique.
    render_interactive_chart(
        # Prix de l'actif principal, découpés sur la période choisie.
        window_closes(closes, window),
        # Symbole et nom de l'actif.
        ticker,
        name,
        # Actif de comparaison (ou None).
        compare_closes=compare_closes,
        compare_name=compare_name,
        # Type de rendement choisi.
        log_returns=log_returns,
        unit=shown_currency,
        compare_unit=compare_unit,
    )
