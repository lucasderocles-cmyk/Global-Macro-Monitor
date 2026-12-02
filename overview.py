# overview.py : construit le tableau "Market Overview" de la page d'accueil
# (un actif représentatif par classe d'actifs, avec son dernier prix et sa variation du jour).

# numpy sert aux calculs numériques ; ici on l'utilise surtout pour sa valeur "NaN" (Not a Number = "valeur manquante").
import numpy as np
# pandas = la librairie des tableaux de données (DataFrame) et des séries temporelles.
import pandas as pd
# Streamlit pour afficher le tableau sur la page.
import streamlit as st

# On réutilise la fonction qui télécharge l'historique de prix (définie dans data.py).
from data import load_closes

# Liste des actifs affichés. Chaque élément est un "tuple" de 3 valeurs : (classe d'actif, symbole Yahoo Finance, nom affiché).
MAIN_SECURITIES = [
    # Pétrole WTI (le symbole "CL=F" est celui du contrat à terme sur Yahoo Finance).
    ("Commodities", "CL=F", "🛢️ WTI Crude Oil"),
    # Taux de change euro / dollar.
    ("FX", "EURUSD=X", "💶 EUR/USD"),
    # Rendement de l'obligation américaine à 10 ans.
    ("Rates", "^TNX", "🇺🇸 US 10Y Yield"),
    # Action Apple.
    ("Equities", "AAPL", "🍎 Apple"),
    # Indice S&P 500.
    ("Index", "^GSPC", "🇺🇸 S&P 500"),
    # ETF d'obligations d'entreprises à haut rendement (risquées).
    ("Credit", "HYG", "💳 US High Yield (HYG)"),
    # Bitcoin en dollars.
    ("Bitcoin", "BTC-USD", "🪙 Bitcoin"),
]


# Décorateur de cache : Streamlit mémorise le résultat pendant 900 secondes (15 min).
# Ainsi on ne retélécharge pas les prix à chaque clic sur la page.
@st.cache_data(ttl=900)
# Fonction qui construit le tableau de données. Le "_" au début du nom signale "usage interne à ce fichier".
def _build_overview_df() -> pd.DataFrame:
    # Liste vide qui va contenir une ligne (un dictionnaire) par actif.
    rows = []
    # Boucle : pour chaque actif de la liste, on "déballe" les 3 valeurs du tuple.
    for asset_class, ticker, name in MAIN_SECURITIES:
        # On initialise les 3 valeurs à "manquant" ; elles seront remplacées si le téléchargement réussit.
        last = change = pct = np.nan
        # "try" : on tente quelque chose qui peut échouer (ex : pas d'internet).
        try:
            # Télécharge l'historique des prix de clôture de cet actif.
            closes = load_closes(ticker)
            # Il faut au moins 2 prix pour calculer une variation.
            if len(closes) >= 2:
                # Dernier prix de clôture (iloc[-1] = dernier élément de la série).
                last = float(closes.iloc[-1])
                # Avant-dernier prix (la veille).
                prev = float(closes.iloc[-2])
                # Variation en valeur absolue : prix d'aujourd'hui moins prix de la veille.
                change = last - prev
                # Variation en % ; si prev vaut 0 on évite la division par zéro en mettant "manquant".
                pct = (change / prev * 100) if prev else np.nan
        # Si une erreur survient dans le "try", on arrive ici.
        except Exception:
            # "pass" = ne rien faire : l'actif apparaîtra avec "n/a" au lieu de faire planter le site.
            pass
        # On ajoute à la liste une ligne du tableau, sous forme de dictionnaire {colonne: valeur}.
        rows.append(
            {
                # Nom de la classe d'actif.
                "Asset Class": asset_class,
                # Nom lisible de l'actif.
                "Name": name,
                # Dernier prix.
                "Last": last,
                # Variation en valeur absolue.
                "Chg": change,
                # Variation en pourcentage.
                "Chg %": pct,
            }
        )
    # On transforme la liste de dictionnaires en tableau pandas (une ligne par actif) et on le renvoie.
    return pd.DataFrame(rows)


# Fonction qui choisit la couleur du texte selon le signe de la variation.
def _color_change(value: float) -> str:
    # Si la valeur est manquante, aucun style particulier.
    if pd.isna(value):
        return ""
    # Vert si hausse, rouge si baisse, gris si variation nulle.
    color = "#2ECC71" if value > 0 else "#E63946" if value < 0 else "#A3A3A3"
    # Renvoie une instruction CSS : couleur choisie + texte en semi-gras.
    return f"color: {color}; font-weight: 600"


# Formate le prix d'une ligne du tableau en texte.
def _format_price_row(row: pd.Series) -> str:
    # Si le prix est manquant, on affiche "n/a" (non disponible).
    if pd.isna(row["Last"]):
        return "n/a"
    # 4 décimales pour les petits nombres (ex : EUR/USD = 1,0971), sinon 2 décimales.
    decimals = 4 if abs(row["Last"]) < 10 else 2
    # Format avec séparateur de milliers et le bon nombre de décimales (ex : 7,340.53).
    return f"{row['Last']:,.{decimals}f}"


# Formate la variation absolue d'une ligne en texte.
def _format_change_row(row: pd.Series) -> str:
    # Variation manquante -> "n/a".
    if pd.isna(row["Chg"]):
        return "n/a"
    # Même règle de décimales que pour le prix (basée sur le niveau du prix).
    decimals = 4 if abs(row["Last"]) < 10 else 2
    # "+" force l'affichage du signe (+1.50 ou -1.50).
    return f"{row['Chg']:+,.{decimals}f}"


# Fonction principale : affiche le tableau sur la page (appelée depuis app.py).
def render_market_overview() -> None:
    # Sous-titre de la section.
    st.subheader("Market Overview")
    # Récupère (ou lit depuis le cache) le tableau de données brut.
    df = _build_overview_df()

    # On travaille sur une copie pour ne pas modifier le tableau d'origine (qui sert encore pour les couleurs).
    display = df.copy()
    # Remplace la colonne "Last" par du texte bien formaté (apply avec axis=1 = ligne par ligne).
    display["Last"] = df.apply(_format_price_row, axis=1)
    # Idem pour la colonne "Chg".
    display["Chg"] = df.apply(_format_change_row, axis=1)

    # "styled" = le tableau avec mise en forme. Les parenthèses permettent d'enchaîner les opérations sur plusieurs lignes.
    styled = (
        # Affiche "Chg %" avec 2 décimales et un signe, et "n/a" quand la valeur est manquante.
        display.style.format({"Chg %": "{:+.2f}%"}, na_rep="n/a")
        # Colore la colonne "Chg" selon le signe des valeurs numériques d'origine (df, pas le texte).
        .apply(lambda col: df["Chg"].map(_color_change), subset=["Chg"])
        # Colore la colonne "Chg %" de la même façon.
        .apply(lambda col: df["Chg %"].map(_color_change), subset=["Chg %"])
    )

    # Affiche le tableau : sans numéros de ligne, sur toute la largeur disponible.
    st.dataframe(styled, hide_index=True, width="stretch")
