"""
RSS feed addresses, grouped by category.

These are public RSS feeds: no API key and no account, so the news feature
works out of the box. A different provider only has to return these URLs or
replace them with its own.
"""

from urllib.parse import quote_plus

from config.settings import Settings


BBC_WORLD = "https://feeds.bbci.co.uk/news/world/rss.xml"
BBC_TECHNOLOGY = "https://feeds.bbci.co.uk/news/technology/rss.xml"
BBC_SCIENCE = "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"
BBC_BUSINESS = "https://feeds.bbci.co.uk/news/business/rss.xml"
THE_VERGE = "https://www.theverge.com/rss/index.xml"


def google_news_url(query=None):
    """Google News RSS, optionally for a topic search."""

    language = str(Settings.NEWS_LANGUAGE or "en-IN")
    country = str(Settings.NEWS_COUNTRY or "IN")
    short_language = language.split("-")[0]

    parameters = (
        f"hl={language}&gl={country}&ceid={country}:{short_language}"
    )

    if query:
        return (
            "https://news.google.com/rss/search?q="
            f"{quote_plus(str(query))}&{parameters}"
        )

    return f"https://news.google.com/rss?{parameters}"


# (feed label, url) pairs per category.
CATEGORY_FEEDS = {
    "top": (
        ("Google News", google_news_url()),
    ),
    "world": (
        ("BBC News", BBC_WORLD),
        ("Google News", google_news_url("world news")),
    ),
    "technology": (
        ("BBC News", BBC_TECHNOLOGY),
        ("The Verge", THE_VERGE),
    ),
    "ai": (
        ("Google News", google_news_url("artificial intelligence")),
    ),
    "science": (
        ("BBC News", BBC_SCIENCE),
    ),
    "business": (
        ("BBC News", BBC_BUSINESS),
    ),
    "india": (
        ("Google News", google_news_url("India")),
    ),
}

CATEGORY_ALIASES = {
    "top": "top",
    "headlines": "top",
    "main": "top",
    "world": "world",
    "international": "world",
    "global": "world",
    "technology": "technology",
    "tech": "technology",
    "ai": "ai",
    "a i": "ai",
    "a.i": "ai",
    "artificial intelligence": "ai",
    "machine learning": "ai",
    "science": "science",
    "sci": "science",
    "business": "business",
    "biz": "business",
    "finance": "business",
    "india": "india",
    "indian": "india",
}


def normalise_category(category):
    """'tech' -> 'technology', or None when it is not a known category."""

    cleaned = str(category or "").strip().lower().strip(" .!?\"'")

    return CATEGORY_ALIASES.get(cleaned)


def feeds_for(category=None):
    """[(label, url)] for a category, or [] when it is a free topic."""

    key = normalise_category(category or Settings.NEWS_DEFAULT_CATEGORY)

    return list(CATEGORY_FEEDS.get(key, ()))
