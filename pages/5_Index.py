# Page "Index" (grands indices boursiers : paniers d'actions résumés en un seul chiffre).

# On importe la fonction qui construit toute la page (définie dans data.py).
from data import render_monitor_with_selector

# Dictionnaire des indices proposés : {nom affiché : (symbole Yahoo, description)}. Le "^" est la convention Yahoo pour un indice.
OPTIONS = {
    # 500 grandes entreprises américaines.
    "S&P 500": ("^GSPC", "S&P 500 index (^GSPC)."),
    # Indice des valeurs technologiques du Nasdaq.
    "Nasdaq Composite": ("^IXIC", "Nasdaq Composite index (^IXIC)."),
    # 30 grandes entreprises industrielles américaines.
    "Dow Jones Industrial Average": ("^DJI", "Dow Jones Industrial Average (^DJI)."),
    # Petites capitalisations américaines.
    "Russell 2000": ("^RUT", "Russell 2000 small-cap index (^RUT)."),
    # Indice de volatilité (la "peur" du marché).
    "VIX": ("^VIX", "CBOE Volatility Index (^VIX)."),
    # Grandes entreprises britanniques.
    "FTSE 100": ("^FTSE", "FTSE 100 index (^FTSE)."),
    # Grandes entreprises japonaises.
    "Nikkei 225": ("^N225", "Nikkei 225 index (^N225)."),
}

# Affiche la page ; la recherche Yahoo est limitée aux indices ("INDEX").
render_monitor_with_selector("Index", OPTIONS, key="index_asset", quote_types={"INDEX"})
