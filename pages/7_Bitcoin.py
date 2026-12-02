# Page "Bitcoin" (cryptomonnaies).

# On importe la fonction qui construit toute la page (définie dans data.py).
from data import render_monitor_with_selector

# Dictionnaire des cryptos proposées : {nom affiché : (symbole Yahoo, description)}. "-USD" = cotée en dollars.
OPTIONS = {
    "Bitcoin": ("BTC-USD", "Bitcoin in US dollars (BTC-USD)."),
    "Ethereum": ("ETH-USD", "Ethereum in US dollars (ETH-USD)."),
    "Solana": ("SOL-USD", "Solana in US dollars (SOL-USD)."),
    "XRP": ("XRP-USD", "XRP in US dollars (XRP-USD)."),
    "Dogecoin": ("DOGE-USD", "Dogecoin in US dollars (DOGE-USD)."),
}

# Affiche la page ; la recherche Yahoo est limitée aux cryptomonnaies ("CRYPTOCURRENCY").
render_monitor_with_selector(
    "Bitcoin", OPTIONS, key="bitcoin_asset", quote_types={"CRYPTOCURRENCY"}
)
