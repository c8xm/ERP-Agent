"""Vetted wording only. An alias can identify a title but never authorize an answer."""

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Entry:
    title: str
    draft: str
    variants: tuple[str, ...]
    sources: tuple[str, ...]


def compact(text):
    s = unicodedata.normalize("NFKC", text).casefold().strip()
    s = re.sub(r"[ \t\u3000]+", "", s)
    s = re.sub(r"^(?:(?:你好|您好|请问一下|请问|想问一下|麻烦问下|问下)[,。!]*)+", "", s)
    s = re.sub(r"^(?:ktpocket-?(?:kt-?)?r|kt-r|酷熵r)(?=[123](?!\d))", "ktr", s)
    s = re.sub(r"^ktr([123])掌机", r"ktr\1", s)
    s = re.sub(r"^(?:ktpocket|ktr)(?=掌机)", "", s)
    s = s.replace("wi-fi", "wifi").replace("咋", "怎么").replace("如何", "怎么")
    return re.sub(r"[呀啊呢嘛啦哈吧]+$", "", s.rstrip("?!。~"))


def load_entries():
    items = {}
    aliases = {}
    for line in Path(__file__).with_name("ktr_faq.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            label, *links = line[1:].split("|")
            sources = (
                label,
                *(
                    f"https://support.google.com/android/answer/{x}?hl=zh-Hans"
                    if x.isdigit()
                    else x
                    for x in links
                ),
            )
            continue
        title, draft, *variants = line.split("|")
        if not variants or title in items or bool(draft) == (label == "仅关联已有标题"):
            raise ValueError(title)
        items[title] = Entry(title, draft, tuple(variants), sources)
        for phrase in (title, *variants):
            key = compact(phrase)
            if not key or aliases.setdefault(key, title) != title:
                raise ValueError(phrase)
    return items, aliases


ENTRIES, ALIASES = load_entries()


def intent(text):
    return ALIASES.get(compact(text))


def identity(text):
    return (
        intent(text)
        or unicodedata.normalize("NFKC", text).casefold().strip().rstrip("。?!").strip()
    )


def compatible(query, title):
    a, b = intent(query), intent(title)
    if a and b:
        return a == b
    pattern = r"ktr\d+"
    left, right = (set(re.findall(pattern, compact(x))) for x in (query, title))
    return not (left and right and left != right)


def equivalent(rows, q, a):
    # Callers scope rows to one tenant. Preserve disagreements and case-specific evidence.
    question = identity(q)
    return next(
        (
            row
            for row in rows
            if "故障案例" not in row.sources
            and row.answer.strip().rstrip("。") == a.strip().rstrip("。")
            and identity(row.question) == question
        ),
        None,
    )


def attach(row, refs):
    if row.status in (None, "pending"):
        row.sources = list(dict.fromkeys([*row.sources, *refs]))
