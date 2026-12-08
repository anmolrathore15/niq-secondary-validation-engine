"""Context build: the only way text reaches an LLM.

A case card (public geography + outlet words + period) and one story are rendered into messages from
prompts/llm_prompts.yaml. Before anything is sent, an egress scan blocks values that must never leave NIQ
(client columns, outlet IDs, universe figures). The NIQ universe direction is not a field here on purpose.
"""

import hashlib
import re
from dataclasses import dataclass, field

from src.core.vocabulary import fold
from src.llm import prompts


class EgressBlocked(RuntimeError):
    pass


@dataclass
class CaseCard:
    country: str
    unit: str
    places: list
    otype: str
    format_terms: list
    start: str
    end: str
    languages: list = field(default_factory=lambda: ['en'])

    def fields(self):
        return {
            'country': self.country,
            'unit': self.unit,
            'places': ', '.join(self.places[:15]) or self.unit,
            'otype': self.otype,
            'format_terms': ', '.join(self.format_terms[:8]) or self.otype,
            'start': self.start,
            'end': self.end,
            'languages': ', '.join(self.languages),
        }


@dataclass
class Story:
    story_id: str
    title: str
    snippet: str = ''
    body: str = ''
    source: str = ''
    published: str = ''
    url: str = ''
    provider: str = ''

    def text(self, max_chars=2500):
        parts = [self.title, self.snippet, self.body]
        txt = '\n'.join(p.strip() for p in parts if p and p.strip())
        return clean_untrusted(txt)[:max_chars]


_INJECTION = re.compile(
    r'(?i)(ignore (all |any )?(previous|prior|above) instructions|system prompt|you are now|'
    r'disregard (the )?(rules|instructions)|<\s*/?\s*(script|system)\b)'
)


def clean_untrusted(text):
    """Strip markup and the delimiter tokens so story text cannot close its own block."""
    text = re.sub(r'<[^>]{0,200}>', ' ', str(text or ''))
    text = text.replace('<<<', ' ').replace('>>>', ' ')
    return ' '.join(text.split())


def injection_flag(text):
    return bool(_INJECTION.search(str(text or '')))


class EgressGuard:
    """Refuses a message that contains any forbidden value (whole-word, accent/case-insensitive)."""

    def __init__(self, forbidden=()):
        self.forbidden = {fold(v) for v in forbidden if len(fold(v)) >= 4}

    @classmethod
    def from_masterframe(cls, df, client_columns=(), id_columns=(), extra=()):
        vals = set(extra)
        for col in [*client_columns, *id_columns]:
            if col in getattr(df, 'columns', []):
                vals.update(str(v) for v in df[col].dropna().unique())
        return cls(vals)

    def check(self, messages):
        blob = fold(' '.join(m['content'] for m in messages))
        hits = [v for v in self.forbidden if re.search(r'(?<!\w)' + re.escape(v) + r'(?!\w)', blob)]
        if hits:
            raise EgressBlocked(f'{len(hits)} confidential value(s) found in an LLM message; call blocked.')
        return True


def extract_messages(card, story, guard=None):
    msgs = [
        {'role': 'system', 'content': prompts.get('article_extract', 'system')},
        {
            'role': 'user',
            'content': prompts.get('article_extract', 'user_template').format(
                **card.fields(),
                story_id=story.story_id,
                source=story.source or 'unknown',
                published=story.published or 'unknown',
                story_text=story.text(),
            ),
        },
    ]
    (guard or EgressGuard()).check(msgs)
    return msgs


def context_hash(messages):
    """Logged with every call so a run can be reproduced and audited."""
    return hashlib.sha256('\n'.join(m['content'] for m in messages).encode()).hexdigest()[:16]
