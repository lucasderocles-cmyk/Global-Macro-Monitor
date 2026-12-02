# Page "Credit" (obligations d'entreprises, suivies via des ETF = fonds cotés en bourse).

# On importe la fonction qui construit toute la page (définie dans data.py).
from data import render_monitor_with_selector

# Dictionnaire des ETF proposés : {nom affiché : (symbole, description)}.
# La description est coupée sur plusieurs lignes pour rester lisible ; c'est toujours un tuple (symbole, texte).
OPTIONS = {
    # Obligations d'entreprises risquées (haut rendement), ETF d'iShares.
    "High Yield Corporate (HYG)": (
        "HYG",
        "iShares iBoxx $ High Yield Corporate Bond ETF (HYG).",
    ),
    # Même catégorie, ETF de SPDR.
    "High Yield Corporate (JNK)": (
        "JNK",
        "SPDR Bloomberg High Yield Bond ETF (JNK).",
    ),
    # Obligations d'entreprises solides (investment grade).
    "Investment Grade Corporate (LQD)": (
        "LQD",
        "iShares iBoxx $ Investment Grade Corporate Bond ETF (LQD).",
    ),
    # Obligations d'États des pays émergents, libellées en dollars.
    "Emerging Market Bonds (EMB)": (
        "EMB",
        "iShares J.P. Morgan USD Emerging Markets Bond ETF (EMB).",
    ),
    # Marché obligataire américain dans son ensemble.
    "Total Bond Market (BND)": (
        "BND",
        "Vanguard Total Bond Market ETF (BND).",
    ),
}

# Affiche la page ; la recherche Yahoo est limitée aux ETF.
render_monitor_with_selector("Credit", OPTIONS, key="credit_asset", quote_types={"ETF"})
