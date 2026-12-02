# Page "Rates" (taux d'intérêt : rendements des obligations d'État américaines).

# On importe la fonction qui construit toute la page (définie dans data.py).
from data import render_monitor_with_selector

# Dictionnaire des taux proposés : {nom affiché : (symbole Yahoo Finance, description)}.
# Les prix de ces symboles sont déjà des rendements exprimés en pourcentage (ex : 4.5 = 4,5 %).
OPTIONS = {
    # Rendement à 5 ans (affiché en premier = sélectionné par défaut).
    "US 5-Year Yield": ("^FVX", "US 5-year Treasury yield (^FVX), in percent."),
    # Rendement à 10 ans (la référence la plus suivie).
    "US 10-Year Yield": ("^TNX", "US 10-year Treasury yield (^TNX), in percent."),
    # Rendement des bons du Trésor à 13 semaines (court terme).
    "US 13-Week Yield": ("^IRX", "US 13-week Treasury bill yield (^IRX), in percent."),
    # Rendement à 30 ans (long terme).
    "US 30-Year Yield": ("^TYX", "US 30-year Treasury yield (^TYX), in percent."),
}

# Affiche la page ; la recherche Yahoo est limitée au type "INDEX" (les taux sont cotés comme des indices).
render_monitor_with_selector("Rates", OPTIONS, key="rates_asset", quote_types={"INDEX"})
