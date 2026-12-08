"""MODULE_CONTRACT: processors/vacancy_links.py
PURPOSE: links in vacancy posts - labels for the model and keys for "same vacancy" checks (DESIGN §9.8).
    The model never sees or writes addresses (project rule): labels [L1], [L2]... are put in the post
    text after
    the link words; the model names a label, and the code substitutes the address.
LINKS: DESIGN §9.8, processors.vacancies
KEYWORDS: link labels, [L1], navigation links, shared links, url_key, name_key, clean_url, tracking parameters
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_LINKS = 60
# Invitations to channels and chats are the post footer, not vacancy pages
_NAVIGATION_RE = re.compile(r"^(?:https?://)?t\.me/(?:\+|joinchat/)", re.IGNORECASE)
# Ad and tracking address parameters do not change the page, but every channel adds its own
_TRACKING_PREFIXES = ("utm_",)
_TRACKING_NAMES = {"erid", "yclid", "gclid", "fbclid", "ysclid"}
_NOT_WORD_RE = re.compile(r"[^\w]+", re.UNICODE)
_WEB_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>]+", re.IGNORECASE)


@dataclass(frozen=True)
class MarkedPost:
    """PURPOSE: post text with link labels, and the mapping of each label to its address."""

    text: str
    labels: dict[str, str]  # label -> address


def is_navigation(url: str, *, allow_homepages: bool = False) -> bool:
    """PURPOSE: True when the link certainly does not lead to a vacancy page: a channel invitation or a site's
    home page (empty path or "/").
    RATIONALE: Telegram turns any word that looks like an address into a link (for example a bank's name with
        a domain, or "ya.ru"), and a vacancy page always has a path after the site name.
    """
    url = url.strip()
    if _NAVIGATION_RE.match(url):
        return True
    return not allow_homepages and urlsplit(url if "://" in url else f"https://{url}").path in ("", "/")


def shared_link_keys(posts_links: list[list[str]], min_posts: int) -> set[str]:
    """PURPOSE: link keys that repeat from post to post in one channel - the footer and service links
    (for example
    "all vacancies", "about the channel"), which do not lead to a particular vacancy. A real vacancy
    link appears
    once or twice in a channel (in its own post and in a digest).
    Args:
        posts_links: link lists of the channel's latest posts, one list per post.
        min_posts: in how many posts a key must appear to count as a service link.
    Returns:
        Keys (url_key values) found in at least min_posts posts; each post counts a key once.
    """
    counts: dict[str, int] = {}
    for links in posts_links:
        for key in {url_key(url) for url in links}:
            counts[key] = counts.get(key, 0) + 1
    return {key for key, count in counts.items() if count >= min_posts}


def _tracking(name: str) -> bool:
    name = name.lower()
    return name in _TRACKING_NAMES or name.startswith(_TRACKING_PREFIXES)


def clean_url(url: str, *, keep_fragment: bool = False) -> str:
    """PURPOSE: the address the user opens: without tracking parameters
    (utm_*, erid, yclid, gclid, fbclid, ysclid)
    and (by default) without the fragment; https:// is added when there is no scheme.
    """
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _tracking(k)])
    fragment = parts.fragment if keep_fragment else ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, fragment))


def url_key(url: str, *, keep_fragment: bool = False) -> str:
    """PURPOSE: identity key of an address: without the scheme, `www.`, tracking parameters and a
    trailing `/`.
    INVARIANTS: addresses with equal keys are treated as the same page.
    """
    parts = urlsplit(clean_url(url, keep_fragment=keep_fragment))
    host = parts.netloc.lower().removeprefix("www.")
    key = f"{host}{parts.path.rstrip('/')}"
    if parts.query:
        key += f"?{parts.query}"
    return f"{key}#{parts.fragment}" if parts.fragment else key


def name_key(title: str, company: str | None) -> str | None:
    """PURPOSE: identity key "title + company" (case-folded, punctuation removed, cut to 512 characters).
    Returns:
        The key, or None when there is no company: one title is held by many companies.
    """
    if not company or not company.strip():
        return None
    words = _NOT_WORD_RE.sub(" ", f"{title} {company}".casefold()).split()
    return " ".join(words)[:512] or None


def mark_links(
    text: str,
    anchors: list[list[str]] | None,
    links: list[str],
    max_chars: int,
    skip_keys: frozenset[str] | set[str] = frozenset(),
    *,
    allow_homepages: bool = False,
    hide_urls: bool = False,
) -> MarkedPost:
    """PURPOSE: put link labels into the post text; returns the text and the label -> address mapping.
    INVARIANTS: at most MAX_LINKS (60) addresses get labels; navigation links and links in skip_keys
        get no label. The key is the raw URL string, so one address written two ways gets two labels, and
        a repeated identical string gets the same label. Labels are placed on the anchors before the text
        is cut to max_chars, so a label may point to an anchor the model does not see in the cut text. The
        link list appended after the text is not counted in that limit. `if not anchors` is true both for
        None and for an empty list.
    RATIONALE: when anchors is None (posts loaded before v0.12) the labels cannot be placed in the
        text, so the links are listed after it in post order.
    Args:
        text: post text.
        anchors: pairs [link text, address] in order (posts.link_anchors); None for old posts - then the links
            are listed after the text, in the order they appear in the post.
        links: all addresses of the post, in order (posts.links).
        max_chars: how many characters of the text the model sees.
        skip_keys: keys of the channel's service links (shared_link_keys); they get no label.
        allow_homepages: keep root URLs for events with a dedicated domain.
        hide_urls: redact addresses from the model text and omit them in the ordered link list.
    """
    labels: dict[str, str] = {}
    by_url: dict[str, str] = {}

    def label_for(url: str) -> str | None:
        if is_navigation(url, allow_homepages=allow_homepages) or (skip_keys and url_key(url) in skip_keys):
            return None
        if url not in by_url:
            if len(by_url) >= MAX_LINKS:
                return None
            by_url[url] = f"L{len(by_url) + 1}"
            labels[by_url[url]] = url
        return by_url[url]

    def model_text(value: str) -> str:
        if not hide_urls:
            return value
        # Strip bare addresses from Telegram entities as well as explicit web URLs.
        for url in sorted(set(links) | {url for _, url in anchors or []}, key=len, reverse=True):
            if url.strip():
                value = value.replace(url, "")
        return _WEB_URL_RE.sub("", value)

    # START_BLOCK: list_links_after_text
    if not anchors:
        listed = [
            f"[{label}]" if hide_urls else f"[{label}] {url}" for url in links if (label := label_for(url))
        ]
        tail = "\n\nСсылки поста по порядку:\n" + "\n".join(listed) if listed else ""
        return MarkedPost(model_text(text)[:max_chars] + tail, labels)
    # END_BLOCK: list_links_after_text

    # START_BLOCK: mark_anchors_in_text
    pieces: list[str] = []
    loose: list[str] = []
    cursor = 0
    for anchor_text, url in anchors:
        label = label_for(url)
        if label is None:
            continue
        position = text.find(anchor_text, cursor) if anchor_text else -1
        if position < 0:
            loose.append(f"[{label}] {anchor_text}".strip())
            continue
        end = position + len(anchor_text)
        pieces.append(f"{text[cursor:end]} [{label}]")
        cursor = end
    pieces.append(text[cursor:])
    marked = model_text("".join(pieces))[:max_chars]
    if loose:
        marked += "\n\nЕщё ссылки поста:\n" + model_text("\n".join(loose))
    return MarkedPost(marked, labels)
    # END_BLOCK: mark_anchors_in_text
