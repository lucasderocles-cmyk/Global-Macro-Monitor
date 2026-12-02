# news.py : récupère et affiche les actualités financières (flux RSS) sur la page d'accueil.
# Un "flux RSS" est une page web spéciale qui liste les derniers articles d'un site, dans un format lisible par un programme.

# "re" = expressions régulières : un outil pour chercher un motif précis dans du texte.
import re
# "time" sert à manipuler les heures et les dates.
import time
# Permet de lancer plusieurs téléchargements en même temps (en parallèle) pour aller plus vite.
from concurrent.futures import ThreadPoolExecutor

# feedparser lit et décode les flux RSS.
import feedparser
# requests permet de télécharger une page web.
import requests
# Streamlit pour l'affichage.
import streamlit as st

# Les 3 lignes de commentaire ci-dessous sont celles de l'auteur : l'ancien flux du Wall Street Journal est figé
# depuis janvier 2025, donc on utilise le flux MarketWatch à la place.
# feeds.a.dj.com (WSJ's public RSS) has been frozen by Dow Jones since Jan 2025
# (Last-Modified header confirms it) even though the URL still returns 200 OK.
# Adresse du flux RSS des actualités générales de marché.
GENERAL_MARKETS_FEED = "http://feeds.marketwatch.com/marketwatch/bulletins/"

# Liste des classes d'actifs : sert à créer un onglet d'actualités par classe.
ASSET_CLASSES = ["Commodities", "FX", "Rates", "Equities", "Index", "Credit", "Bitcoin"]

# Dictionnaire {classe d'actif : adresse du flux RSS du Financial Times pour ce sujet}.
FT_ASSET_FEEDS = {
    "Commodities": "https://www.ft.com/commodities?format=rss",
    "FX": "https://www.ft.com/currencies?format=rss",
    "Rates": "https://www.ft.com/capital-markets?format=rss",
    "Equities": "https://www.ft.com/equities?format=rss",
    "Index": "https://www.ft.com/markets?format=rss",
    "Credit": "https://www.ft.com/capital-markets?format=rss",
    "Bitcoin": "https://www.ft.com/bitcoin?format=rss",
}

# Même principe avec les flux RSS d'Investing.com (un numéro de rubrique par sujet).
INVESTING_ASSET_FEEDS = {
    "Commodities": "https://www.investing.com/rss/news_11.rss",
    "FX": "https://www.investing.com/rss/news_1.rss",
    "Rates": "https://www.investing.com/rss/news_14.rss",
    "Equities": "https://www.investing.com/rss/news_25.rss",
    "Index": "https://www.investing.com/rss/news_25.rss",
    "Credit": "https://www.investing.com/rss/news_14.rss",
    "Bitcoin": "https://www.investing.com/rss/news_301.rss",
}

# En-têtes HTTP qu'on envoie pour se faire passer pour un vrai navigateur (certains sites bloquent les programmes).
_BROWSER_HEADERS = {
    # "User-Agent" = l'identité du navigateur (ici Chrome sous Windows).
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    # Types de contenu acceptés.
    "Accept": "text/html,application/xhtml+xml",
    # Langue préférée.
    "Accept-Language": "en-US,en;q=0.9",
    # Page "d'origine" prétendue (ici Google).
    "Referer": "https://www.google.com/",
}

# Motif de recherche : trouve dans le code HTML d'un article la balise <meta property="og:image" ...>,
# qui contient l'adresse de l'image de couverture. Les parenthèses "capturent" l'adresse de l'image.
_OG_IMAGE_RE = re.compile(r'<meta property="og:image" content="([^"]+)"')


# Cache d'une heure : la même image n'est pas recherchée deux fois.
@st.cache_data(ttl=3600)
# Fonction qui va chercher l'image de couverture d'un article. Elle renvoie du texte (l'adresse) ou None si rien trouvé.
def _fetch_og_image(article_url: str) -> str | None:
    # On tente le téléchargement ; il peut échouer (site bloqué, lent...).
    try:
        # Télécharge la page de l'article, avec nos faux en-têtes de navigateur, en abandonnant après 5 secondes.
        resp = requests.get(article_url, headers=_BROWSER_HEADERS, timeout=5)
        # Cherche le motif og:image dans le texte de la page.
        match = _OG_IMAGE_RE.search(resp.text)
        # Si trouvé : renvoie l'adresse capturée (en corrigeant "&amp;" qui est la façon d'écrire "&" en HTML). Sinon None.
        return match.group(1).replace("&amp;", "&") if match else None
    # En cas d'erreur quelconque...
    except Exception:
        # ...on renvoie None (pas d'image) plutôt que de faire planter le site.
        return None


# Cache de 5 minutes : les actualités se rafraîchissent au plus toutes les 5 minutes.
@st.cache_data(ttl=300)
# Récupère les derniers articles d'un flux. "limit" = nombre max d'articles ; "with_images" = chercher aussi les images.
def fetch_news(feed_url: str, limit: int = 4, with_images: bool = False) -> list[dict[str, str]]:
    # On tente de lire le flux.
    try:
        # Télécharge et décode le flux RSS.
        parsed = feedparser.parse(feed_url)
    # Si ça échoue...
    except Exception:
        # ...on renvoie une liste vide (aucun article).
        return []

    # Liste qui contiendra nos articles (un dictionnaire par article).
    items = []
    # On parcourt les "limit" premiers articles du flux ([:limit] = tranche du début jusqu'à limit).
    for entry in parsed.entries[:limit]:
        # Date de publication en texte brut (chaîne vide si absente).
        published = entry.get("published", "")
        # Si le flux fournit une date "décodée", on la remet dans un format lisible, ex : "Nov 18, 2026 09:46".
        if entry.get("published_parsed"):
            published = time.strftime("%b %d, %Y %H:%M", entry.published_parsed)

        # Par défaut, pas d'image.
        image_url = None
        # Certains flux donnent une miniature dans "media_thumbnail".
        thumbnails = entry.get("media_thumbnail")
        # D'autres donnent une pièce jointe ("enclosures") qui peut être une image.
        enclosures = entry.get("enclosures")
        # Si une miniature existe, on prend la première.
        if thumbnails:
            image_url = thumbnails[0].get("url")
        # Sinon, si une pièce jointe existe, on prend l'adresse de la première.
        elif enclosures:
            image_url = enclosures[0].get("href")

        # On ajoute l'article à la liste sous forme de dictionnaire.
        items.append(
            {
                # Titre de l'article ("Untitled" s'il n'y en a pas).
                "title": entry.get("title", "Untitled"),
                # Lien vers l'article.
                "link": entry.get("link", ""),
                # Date de publication mise en forme.
                "published": published,
                # Adresse de l'image (ou None).
                "image": image_url,
            }
        )

    # Si on a demandé les images, on complète celles qui manquent.
    if with_images:
        # Liste des articles sans image mais qui ont un lien (c'est une "compréhension de liste" : une boucle écrite en une ligne).
        missing = [item for item in items if not item["image"] and item["link"]]
        # S'il y en a au moins un...
        if missing:
            # On crée un groupe de "travailleurs" : un par article, pour télécharger tout en parallèle.
            with ThreadPoolExecutor(max_workers=len(missing)) as pool:
                # pool.map applique _fetch_og_image à chaque article manquant et renvoie les résultats dans l'ordre.
                images = pool.map(lambda item: _fetch_og_image(item["link"]), missing)
            # zip associe chaque article avec l'image trouvée pour lui (même ordre).
            for item, image_url in zip(missing, images):
                # On enregistre l'adresse de l'image dans l'article.
                item["image"] = image_url

    # On renvoie la liste finale des articles.
    return items


# Affiche UN article (avec ou sans image).
def _render_headline(item: dict[str, str]) -> None:
    # Cas 1 : l'article a une image.
    if item["image"]:
        # On découpe l'espace en 2 colonnes : image (1 part) et texte (3 parts de large).
        img_col, text_col = st.columns([1, 3])
        # Dans la colonne de gauche : l'image.
        with img_col:
            st.image(item["image"])
        # Dans la colonne de droite : le titre (un lien cliquable en syntaxe Markdown [texte](adresse)).
        with text_col:
            st.markdown(f"[{item['title']}]({item['link']})")
            # Si la date existe, on l'affiche en petit sous le titre.
            if item["published"]:
                st.caption(item["published"])
    # Cas 2 : pas d'image.
    else:
        # Titre cliquable.
        st.markdown(f"[{item['title']}]({item['link']})")
        # Date en petit, si elle existe.
        if item["published"]:
            st.caption(item["published"])
    # Ligne de séparation entre deux articles.
    st.divider()


# Affiche une colonne de sources (ex : toute la colonne "Financial Times").
def _render_source_column(source: str, items: list[dict[str, str]]) -> None:
    # Nom de la source en gras (** ** = gras en Markdown).
    st.markdown(f"**{source}**")
    # Si la liste est vide (flux indisponible)...
    if not items:
        # ...on affiche un message plutôt qu'un trou.
        st.caption("No headlines available right now.")
        # Et on quitte la fonction.
        return
    # Sinon, on affiche chaque article l'un après l'autre.
    for item in items:
        _render_headline(item)


# "fragment" : cette partie de la page se met à jour toute seule toutes les 5 minutes, sans recharger le reste de la page.
@st.fragment(run_every="5m")
# Fonction principale de la section actualités (appelée depuis app.py).
def render_news_section() -> None:
    # Sous-titre de la section.
    st.subheader("Markets News")
    # Affiche l'heure du dernier rafraîchissement (%H:%M:%S = heures:minutes:secondes).
    st.caption(f"Last refreshed {time.strftime('%H:%M:%S')} · auto-updates every 5 minutes")

    # Titre de la ligne des actualités générales.
    st.markdown("**MarketWatch — General Markets**")
    # Récupère 6 articles du flux général (variable nommée "wsj" pour des raisons historiques : c'était le flux WSJ avant).
    wsj_items = fetch_news(GENERAL_MARKETS_FEED, limit=6)
    # Si aucun article n'a été récupéré...
    if not wsj_items:
        # ...message d'information.
        st.caption("No headlines available right now.")
    # Sinon...
    else:
        # On crée autant de colonnes que d'articles : ils s'affichent côte à côte.
        wsj_cols = st.columns(len(wsj_items))
        # zip associe chaque colonne à son article.
        for col, item in zip(wsj_cols, wsj_items):
            # "with col" = tout ce qui suit s'affiche dans cette colonne.
            with col:
                # Titre cliquable.
                st.markdown(f"[{item['title']}]({item['link']})")
                # Date en petit.
                if item["published"]:
                    st.caption(item["published"])

    # Titre de la zone des actualités par classe d'actifs.
    st.markdown("**By Asset Class — Financial Times & Investing.com**")
    # Crée une rangée d'onglets : un par classe d'actifs.
    tabs = st.tabs(ASSET_CLASSES)
    # On associe chaque onglet à sa classe d'actifs.
    for tab, asset_class in zip(tabs, ASSET_CLASSES):
        # Tout ce qui suit s'affiche dans cet onglet.
        with tab:
            # Deux colonnes côte à côte : Financial Times à gauche, Investing.com à droite.
            ft_col, investing_col = st.columns(2)
            # Colonne de gauche.
            with ft_col:
                # Récupère 3 articles du FT pour cette classe d'actifs, avec recherche d'images.
                ft_items = fetch_news(
                    FT_ASSET_FEEDS[asset_class], limit=3, with_images=True
                )
                # Affiche la colonne.
                _render_source_column("Financial Times", ft_items)
            # Colonne de droite.
            with investing_col:
                # Récupère 3 articles d'Investing.com (sans images).
                investing_items = fetch_news(
                    INVESTING_ASSET_FEEDS[asset_class], limit=3
                )
                # Affiche la colonne.
                _render_source_column("Investing.com", investing_items)
