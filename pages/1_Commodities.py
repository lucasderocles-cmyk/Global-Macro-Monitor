# Page "Commodities" (matières premières). Chaque fichier du dossier pages/ est une page du site.
# Toute la logique (téléchargement, calculs, graphique) est dans data.py : ici on décrit seulement les actifs proposés.

# On importe la fonction qui affiche une page complète avec sélecteur d'actif, métriques et graphique.
from data import render_monitor_with_selector

# Le catalogue élargi : plus de 160 matières (bourses chinoises, Banque mondiale, contrats Yahoo), rangées par groupe.
from commodity_catalog import build_catalog, eia_key

# Dictionnaire des actifs mis en avant : {nom affiché : (symbole, description)}.
# Les symboles "CN:" viennent des bourses chinoises et "WB:" de la Banque mondiale (voir commodity_catalog.py).
OPTIONS = {
    "WTI Crude Oil": ("CL=F", "WTI crude oil futures (CL=F)."),
    "Brent Crude Oil": ("BZ=F", "Brent crude oil futures (BZ=F)."),
    "Gold": ("GC=F", "Gold futures (GC=F)."),
    "Silver": ("SI=F", "Silver futures (SI=F)."),
    "Natural Gas": ("NG=F", "Henry Hub natural gas futures (NG=F)."),
    "Copper": ("HG=F", "Copper futures (HG=F)."),
    "Aluminum": ("ALI=F", "Aluminum futures (ALI=F), COMEX."),
    "Natural rubber (SHFE)": ("CN:RU0", "Natural rubber, SHFE main contract, daily, CNY per tonne."),
    "PET bottle chip (ZCE)": ("CN:PR0", "Bottle-grade PET resin, ZCE main contract, daily, CNY per tonne."),
    "Industrial silicon (GFEX)": ("CN:SI0", "Industrial (metal) silicon, GFEX main contract, daily, CNY per tonne."),
}

# Prix SPOT (livraison immédiate) du pétrole et du gaz : disponibles seulement si la clé EIA est dans .streamlit/secrets.toml.
if eia_key():
    OPTIONS.update(
        {
            "WTI spot (Cushing, EIA)": ("EIA:RWTC", "WTI crude oil SPOT price, Cushing OK, EIA, daily, USD per barrel."),
            "Brent spot (Europe, EIA)": ("EIA:RBRTE", "Brent crude oil SPOT price, EIA, daily, USD per barrel."),
            "Henry Hub gas spot (EIA)": ("EIA:RNGWHHD", "Henry Hub natural gas SPOT price, EIA, daily, USD per mmbtu."),
        }
    )

# Les groupes du menu "Browse by group" : "Featured" d'abord, puis le catalogue complet.
GROUPS = {"Featured": OPTIONS, **build_catalog()}

# Affiche la page. Arguments : le titre, les options ci-dessus, une clé unique (pour que Streamlit distingue les pages),
# les types d'actifs autorisés dans la recherche Yahoo (ici : contrats à terme et ETF), et les groupes du catalogue.
render_monitor_with_selector(
    "Commodities", OPTIONS, key="commodities_asset", quote_types={"FUTURE", "ETF"}, groups=GROUPS
)
