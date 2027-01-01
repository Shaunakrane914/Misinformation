"""Local Chromium interaction regression. Use public card metadata exported from a live run."""
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
site = root / "frontend"
cards = json.loads(Path(sys.argv[1]).read_text(encoding='utf8'))
assert len(cards) >= 3


def serve(route):
    url = urlsplit(route.request.url)
    if url.hostname != "localhost":
        return route.abort()
    target = (site / (url.path.strip("/") or "index.html")).resolve()
    if target.is_relative_to(site) and target.is_file():
        return route.fulfill(path=target)
    return route.fulfill(status=404, body="")


with sync_playwright() as p:
    browser = p.chromium.launch(args=['--enable-unsafe-swiftshader'])
    for width in [1380, 390]:
        page = browser.new_page(viewport={"width": width, "height": 870}, reduced_motion='reduce')
        page.route('**/*', serve)
        page.on("pageerror", lambda err: print(str(err)[:120]))
        page.goto('http://localhost/')
        page.evaluate("""rows => {
          const host = document.querySelector('#content');
          document.querySelector('#workspace').hidden = false;
          document.querySelector('#cover').hidden = true;
          window.shelf = window.AegisResearch.createArticleList(host);
          shelf.update({phase:'harvesting',fetched_articles:rows.slice(0,2)});
        }""", cards)
        page.locator('.collection-tools').wait_for(timeout=8000)
        page.locator('.article-copy button').first.click()
        page.locator('.collection-tools select').first.select_option('saved')
        page.evaluate("""rows => {
          shelf.update({phase:'harvesting',fetched_articles:rows});
          shelf.setReport({unified_report:{article_library:{items:rows,highlights:[rows[0].id]}}});
        }""", cards)
        assert page.locator('.article-copy:visible').count() == 1
        page.locator('.collection-tools select').first.select_option('all')
        assert page.locator('.article-copy:visible').count() == len(cards)
        page.locator('.collection-tools input').fill('zz-no-matches-zz')
        assert page.locator('.article-copy:visible').count() == 0
        page.locator('.collection-tools input').fill('')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.locator('.collection-tools input').blur()
        page.locator('.aegis-sources').screenshot(path=root / f"docs/production-audit/reader-{width}.png")
        print('PASS',width)
        page.close()
    browser.close()
