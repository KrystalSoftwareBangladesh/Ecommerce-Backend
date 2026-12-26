"""
Text shown under a blog post title on list cards.

A post's own ``summary`` wins. When it is empty the card shows the start of
the content instead: tags removed, entities decoded, whitespace collapsed,
at most ``CARD_SUMMARY_LENGTH`` characters, cut at a word boundary with an
ellipsis. Nothing is stored; the list serializer computes it per response.
"""
import html
import re

CARD_SUMMARY_LENGTH = 160
# The list reads only this much of each post's content to build the fallback.
CONTENT_HEAD_LENGTH = 4000

ELLIPSIS = '\u2026'


def _plain_text(markup):
    markup = re.sub(
        r'<(script|style)\b.*?</\1>', ' ', markup or '',
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = html.unescape(re.sub(r'<[^>]*>', ' ', markup))
    return re.sub(r'\s+', ' ', text).strip()


def build_card_summary(summary, content, max_length=CARD_SUMMARY_LENGTH):
    own = re.sub(r'\s+', ' ', summary or '').strip()
    if own:
        return own

    text = _plain_text(content)
    if len(text) <= max_length:
        return text

    room = max_length - 1  # one character is the ellipsis
    window = text[:room + 1]
    cut = window.rfind(' ')
    body = window[:cut] if cut > room * 0.6 else text[:room]
    return body.rstrip(' .,;:!?-') + ELLIPSIS
