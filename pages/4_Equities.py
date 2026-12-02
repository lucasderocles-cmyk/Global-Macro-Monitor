# Page "Equities" (actions de grandes entreprises).

# On importe la fonction qui construit toute la page (définie dans data.py).
from data import render_monitor_with_selector

# Dictionnaire des actions proposées : {nom affiché : (symbole boursier, description)}.
OPTIONS = {
    "Apple": ("AAPL", "Apple Inc. (AAPL)."),
    "Microsoft": ("MSFT", "Microsoft Corp. (MSFT)."),
    "Alphabet": ("GOOGL", "Alphabet Inc. (GOOGL)."),
    "Amazon": ("AMZN", "Amazon.com Inc. (AMZN)."),
    "NVIDIA": ("NVDA", "NVIDIA Corp. (NVDA)."),
    "Tesla": ("TSLA", "Tesla Inc. (TSLA)."),
    "Meta Platforms": ("META", "Meta Platforms Inc. (META)."),
}

# Affiche la page ; la recherche Yahoo est limitée aux actions ("EQUITY").
# Les parenthèses permettent d'écrire l'appel sur plusieurs lignes.
render_monitor_with_selector(
    "Equities", OPTIONS, key="equities_asset", quote_types={"EQUITY"}
)
