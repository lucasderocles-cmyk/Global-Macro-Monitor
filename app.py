# app.py = le "chef d'orchestre" : c'est le fichier qu'on lance avec `streamlit run app.py`.
# Il définit la page d'accueil, le menu latéral (la navigation) et le style visuel commun.

# On importe la librairie Streamlit (qui transforme du Python en site web) et on la renomme "st" pour écrire moins.
import streamlit as st

# On importe la fonction qui affiche la section "actualités" (définie dans le fichier news.py).
from news import render_news_section
# On importe la fonction qui affiche le tableau "Market Overview" (définie dans overview.py).
from overview import render_market_overview

# Réglages de la page. Doit être la TOUTE PREMIÈRE commande Streamlit du script.
st.set_page_config(
    # Titre affiché dans l'onglet du navigateur.
    page_title="Global Macro Monitor",
    # "wide" = la page utilise toute la largeur de l'écran (au lieu d'une colonne centrée étroite).
    layout="wide",
    # Le menu latéral est ouvert dès l'arrivée sur le site.
    initial_sidebar_state="expanded",
)

# st.markdown permet d'écrire du texte formaté. Ici on s'en sert pour injecter du CSS (le langage qui gère l'apparence d'une page web).
# Dans le bloc CSS ci-dessous :
#   - "a { color: #E63946 }" colore tous les liens en rouge (et sans soulignement) ; au survol ils s'éclaircissent et se soulignent.
#   - "stSidebar" fixe la largeur du menu latéral à 230 pixels.
#   - "stSidebarNavLink" règle l'apparence des boutons du menu : coins arrondis, marges, taille du texte et des icônes.
#   - "stMetric" transforme chaque indicateur chiffré en petite carte (fond léger, bordure fine, coins arrondis).
#   - ":hover" colore légèrement le bouton quand la souris passe dessus.
#   - "aria-current=page" met en évidence la page actuellement ouverte (fond rouge clair + barre rouge à gauche).
st.markdown(
    """
    <style>
    a { color: #E63946 !important; text-decoration: none; }
    a:hover { color: #FF6B6B !important; text-decoration: underline; }

    [data-testid="stSidebar"] {
        width: 230px !important;
        min-width: 230px !important;
    }
    [data-testid="stSidebarNavLink"] {
        border-radius: 8px;
        padding: 0.65rem 0.85rem;
        margin: 0.15rem 0.5rem;
    }
    [data-testid="stSidebarNavLink"] p {
        font-size: 1.1rem;
        font-weight: 500;
    }
    [data-testid="stSidebarNavLink"] span[data-testid="stIconMaterial"] {
        font-size: 1.35rem;
    }
    [data-testid="stMetric"] {
        background-color: rgba(128, 128, 128, 0.08);
        border: 1px solid rgba(128, 128, 128, 0.2);
        border-radius: 12px;
        padding: 0.8rem 1rem;
        min-height: 7.4rem;
    }
    [data-testid="stSidebarNavLink"]:hover {
        background-color: rgba(230, 57, 70, 0.12);
    }
    [data-testid="stSidebarNavLink"][aria-current="page"] {
        background-color: rgba(230, 57, 70, 0.18);
        border-left: 3px solid #E63946;
    }
    </style>
    """,
    # Par sécurité, Streamlit bloque le HTML/CSS brut. Ce paramètre l'autorise (on sait que notre CSS est sûr).
    unsafe_allow_html=True,
)


# Définition de la fonction "home" = le contenu de la page d'accueil. "-> None" signifie qu'elle ne renvoie rien.
def home() -> None:
    # Grand titre de la page.
    st.title("Global Macro Monitor")
    # Texte d'introduction (les deux chaînes entre guillemets sont collées ensemble en une seule phrase).
    st.write(
        "Use the sidebar to open a page for each asset class. "
        "Each page lets you pick from a handful of representative assets."
    )

    # Trace une ligne horizontale de séparation.
    st.divider()
    # Affiche le tableau des 7 actifs principaux (code dans overview.py).
    render_market_overview()

    # Nouvelle ligne de séparation.
    st.divider()
    # Affiche les actualités (code dans news.py).
    render_news_section()


# On construit le menu de navigation. st.navigation reçoit la liste de toutes les pages du site.
pg = st.navigation(
    [
        # Page d'accueil : elle utilise la fonction home() ci-dessus. default=True = c'est la page affichée au départ.
        st.Page(home, title="Home", default=True, icon=":material/home:"),
        # Les pages suivantes sont des fichiers du dossier "pages/". Chacune a un titre et une icône (bibliothèque Material).
        st.Page(
            "pages/1_Commodities.py", title="Commodities", icon=":material/oil_barrel:"
        ),
        # Page "Commodity Map" : production des matières premières par pays, sur une carte du monde.
        st.Page("pages/8_Commodity_Map.py", title="Supply Map", icon=":material/public:"),
        # Page "Risk Monitor" : catastrophes naturelles, conflits et tensions politiques, et leur lien avec les matières premières.
        st.Page("pages/9_Risk_Monitor.py", title="Risk Monitor", icon=":material/warning:"),
        # Page des devises (FX = foreign exchange).
        st.Page("pages/2_FX.py", title="FX", icon=":material/currency_exchange:"),
        # Page des taux d'intérêt.
        st.Page("pages/3_Rates.py", title="Rates", icon=":material/percent:"),
        # Page des actions.
        st.Page(
            "pages/4_Equities.py", title="Equities", icon=":material/trending_up:"
        ),
        # Page des indices boursiers.
        st.Page(
            "pages/5_Index.py", title="Index", icon=":material/candlestick_chart:"
        ),
        # Page du crédit (obligations d'entreprises).
        st.Page("pages/6_Credit.py", title="Credit", icon=":material/account_balance:"),
        # Page du Bitcoin et des cryptos.
        st.Page(
            "pages/7_Bitcoin.py", title="Bitcoin", icon=":material/currency_bitcoin:"
        ),
    ],
    # Le menu est placé dans la barre latérale (à gauche).
    position="sidebar",
    # Le menu est déplié (pas replié).
    expanded=True,
)
# Exécute la page choisie par l'utilisateur dans le menu. Sans cette ligne, rien ne s'afficherait.
pg.run()
