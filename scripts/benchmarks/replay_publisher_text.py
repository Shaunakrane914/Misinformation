"""Replay six local Mozilla Readability fixtures through Aegis' typed web reader.

Run from the repository root with python -m scripts.benchmarks.replay_publisher_text
PATH_TO_READABILITY/test/test-pages. Only aggregate numbers are printed.
"""
import argparse
import re
from pathlib import Path
from statistics import mean

from bs4 import BeautifulSoup

from backend.services.agent_reach.channels import (
    CandidateSource,
    FetchedDocument,
    RetrievalRequest,
)
from backend.services.agent_reach.native.adapters.web import WebAdapter

CASES = ("bbc-1", "cnn", "cnet", "engadget", "nytimes-1", "theverge")


def phrases(text):
    words = re.findall(r"\w+", text.casefold())
    return set(zip(*(words[i:] for i in range(5)), strict=False))


def previous_reader(markup):
    """WebAdapter.normalize text path at 142d08b."""
    for tag in ("script", "style"):
        markup = re.sub(rf"<{tag}[^>]*>[\s\S]*?</{tag}>", "", markup, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", markup)).strip()[:4000]


def replay(root):
    previous, current = [], []
    for case in CASES:
        markup = (root / case / "source.html").read_text(encoding="utf-8")
        expected = (root / case / "expected.html").read_text(encoding="utf-8")
        reference = phrases(BeautifulSoup(expected, "lxml").get_text(" ", strip=True))
        doc = FetchedDocument(url=f"https://archive.example/{case}", raw_content=markup)
        article, = WebAdapter().normalize(doc, CandidateSource(), RetrievalRequest())
        previous.append(len(phrases(previous_reader(markup)) & reference) / len(reference))
        current.append(len(phrases(article.content) & reference) / len(reference))
        print(f"{case:12s} {previous[-1]:7.2%} {current[-1]:7.2%}")
    print(f"Mean         {mean(previous):7.2%} {mean(current):7.2%}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    replay(parser.parse_args().root)
