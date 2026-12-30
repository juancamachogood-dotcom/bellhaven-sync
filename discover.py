"""Step 1. Find Bellhaven community pages and record where each was listed."""

from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
import re
import sqlite3
from urllib.parse import urljoin

import requests

HOME = "https://analyst-assessment-production.up.railway.app/"
DIRECTORY = urljoin(HOME, "communities")
DB = Path(__file__).with_name("bellhaven.sqlite3")


class Page(HTMLParser):
    """Small HTML parser for the links and text used by this scraper."""

    def __init__(self, content):
        super().__init__()
        self.anchors = []
        self.text_parts = []
        self._tag_stack = []
        self._active_anchors = []
        self.feed(content.decode("utf-8", errors="replace"))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            anchor = {
                "href": attrs.get("href"),
                "in_pager": any(
                    "pager" in classes for classes in self._tag_stack
                ),
                "text": [],
            }
            self.anchors.append(anchor)
            self._active_anchors.append(anchor)
        self._tag_stack.append(attrs.get("class", "").split())

    def handle_endtag(self, tag):
        if tag == "a" and self._active_anchors:
            self._active_anchors.pop()
        if self._tag_stack:
            self._tag_stack.pop()

    def handle_data(self, data):
        if data.strip():
            self.text_parts.append(data.strip())
            for anchor in self._active_anchors:
                anchor["text"].append(data)

    def get_text(self, separator=" ", strip=False):
        text = separator.join(self.text_parts)
        return text.strip() if strip else text


def fetch(session, url):
    response = session.get(url, timeout=15)
    response.raise_for_status()
    return Page(response.content)


def facility_links(page):
    # The trailing slash excludes /communities and /communities?page=2.
    links = set()
    for anchor in page.anchors:
        href = anchor["href"]
        if not href or not href.startswith("/communities/"):
            continue
        facility_url = urljoin(HOME, href)
        path = facility_url.split("?", 1)[0].split("#", 1)[0]
        if path.rstrip("/") != urljoin(HOME, "/communities").rstrip("/"):
            links.add(facility_url)
    return links


def next_page(page):
    for anchor in page.anchors:
        if (
            anchor["in_pager"]
            and anchor["href"]
            and "".join(anchor["text"]).strip().startswith("Next")
        ):
            return urljoin(HOME, anchor["href"])
    return None


def check_count(page, pattern, urls):
    match = re.search(pattern, page.get_text(" ", strip=True))
    if not match or int(match[1]) != len(urls):
        expected = match[1] if match else "unknown"
        raise ValueError(
            f"Found {len(urls)} distinct links, "
            f"expected {expected}. Check the site."
        )


def discover(session):
    home = fetch(session, HOME)
    sources = {HOME: facility_links(home)}
    directory_links = set()
    url = DIRECTORY
    while url:
        if url in sources or url.split("?")[0] != DIRECTORY:
            raise ValueError(f"Unexpected pagination link: {url}")
        page = fetch(session, url)
        sources[url] = facility_links(page)
        directory_links.update(sources[url])
        url = next_page(page)

    # A partial scrape could make active facilities look like removals.
    check_count(page, r"(\d+) communities listed", directory_links)
    check_count(
        home,
        r"serve (\d+) communities",
        directory_links | sources[HOME],
    )
    return sources


def save(db, sources):
    # Refresh only the latest discovery results, in one transaction.
    with db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS discovered_links (
                source_url TEXT NOT NULL,
                facility_url TEXT NOT NULL,
                PRIMARY KEY (source_url, facility_url)
            )
        """)
        db.execute("DELETE FROM discovered_links")
        for source, links in sources.items():
            db.executemany(
                "INSERT INTO discovered_links VALUES (?, ?)",
                [(source, link) for link in sorted(links)],
            )


if __name__ == "__main__":
    with requests.Session() as session:
        sources = discover(session)
    for source, links in sources.items():
        print(f"{len(links):2}  {source}")
    with closing(sqlite3.connect(DB)) as db:
        save(db, sources)
        total = db.execute(
            "SELECT COUNT(DISTINCT facility_url) FROM discovered_links"
        )
        print(f"{total.fetchone()[0]} unique facility URLs saved to {DB.name}")
