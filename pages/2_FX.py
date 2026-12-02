# Page "FX" (marché des changes = taux de change entre devises).

# On importe la fonction qui construit toute la page (définie dans data.py).
from data import render_monitor_with_selector

# Dictionnaire des devises proposées : {nom affiché : (symbole Yahoo Finance, description)}.
OPTIONS = {
    # Euro contre dollar américain. "=X" à la fin du symbole signifie "taux de change".
    "EUR/USD": ("EURUSD=X", "Euro / US dollar spot (EURUSD=X)."),
    # Dollar contre yen (le symbole Yahoo "JPY=X" est volontairement écrit sans le "USD").
    "USD/JPY": ("JPY=X", "US dollar / Japanese yen spot (JPY=X)."),
    # Livre sterling contre dollar.
    "GBP/USD": ("GBPUSD=X", "British pound / US dollar spot (GBPUSD=X)."),
    # Dollar contre franc suisse.
    "USD/CHF": ("CHF=X", "US dollar / Swiss franc spot (CHF=X)."),
    # Dollar australien contre dollar américain.
    "AUD/USD": ("AUDUSD=X", "Australian dollar / US dollar spot (AUDUSD=X)."),
    # Dollar contre yuan chinois.
    "USD/CNY": ("CNY=X", "US dollar / Chinese yuan spot (CNY=X)."),
}

# Affiche la page ; la recherche Yahoo est limitée aux devises ("CURRENCY").
render_monitor_with_selector("FX", OPTIONS, key="fx_asset", quote_types={"CURRENCY"})
