from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from playwright.sync_api import Browser, Page, Playwright, sync_playwright


BASE_URL = "https://ekantipur.com"
ENTERTAINMENT_URL = "https://ekantipur.com/entertainment"
CARTOON_URL = "https://ekantipur.com/cartoon"


def build_empty_payload() -> dict[str, Any]:
    return {
        "entertainment_news": [],
        "cartoon_of_the_day": {
            "title": None,
            "image_url": None,
            "author": None,
        },
    }


def clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    value = " ".join(value.split())
    return value or None


def make_abs_url(url: str | None, base: str = BASE_URL) -> str | None:
    if not url:
        return None
    return urljoin(base, url.strip())


def first_attr(locator, attrs: list[str]) -> str | None:
    for attr in attrs:
        value = locator.get_attribute(attr)
        value = clean_text(value)
        if value:
            return value
    return None


# Function A: launch browser and page setup.
def launch_browser_and_page_setup(playwright: Playwright, headless: bool) -> tuple[Browser, Page]:
    browser = playwright.chromium.launch(headless=headless)
    page = browser.new_page()
    page.set_default_timeout(15000)
    return browser, page


# Function B: homepage load and readiness wait.
def load_homepage(page: Page) -> None:
    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=120000)
    # Extra settle time for dynamic blocks and lazy placeholders.
    page.wait_for_timeout(2500)
    page.wait_for_selector("a", timeout=30000)


# Function C: navigate to Entertainment and wait for cards.
def navigate_to_entertainment(page: Page) -> None:
    clicked = False

    try:
        nav = page.locator("a[href='https://ekantipur.com/entertainment']").first
        if nav.count() > 0:
            nav.click(timeout=6000)
            clicked = True
    except Exception:
        clicked = False

    if not clicked:
        try:
            nav = page.locator("a:has-text('मनोरञ्जन')").first
            if nav.count() > 0:
                nav.click(timeout=6000)
                clicked = True
        except Exception:
            clicked = False

    if not clicked:
        page.goto(ENTERTAINMENT_URL, wait_until="domcontentloaded", timeout=120000)

    page.wait_for_timeout(2500)
    page.wait_for_selector(
        "section.category-news article.article, div.category-inner-wrapper, article.article",
        timeout=30000,
    )

    # Trigger lazy-loading by gentle scrolling before extraction.
    for _ in range(4):
        page.mouse.wheel(0, 1200)
        page.wait_for_timeout(500)
    page.mouse.wheel(0, -2400)
    page.wait_for_timeout(500)


def _extract_entertainment_cards_js(page: Page) -> list[dict[str, Any]]:
    return page.evaluate(
        """
        () => {
            const cleanText = (v) => {
                if (v == null) return null;
                v = (v + '').replace(/\\s+/g, ' ').trim();
                return v || null;
            };

            const abs = (u) => {
                if (!u) return null;
                try { return new URL(u, location.origin).href; } catch { return u; }
            };

            const getImage = (root) => {
                const img = root.querySelector('div.article-image img, div.category-image img, img');
                if (!img) return null;
                return abs(
                    img.getAttribute('src') ||
                    img.getAttribute('data-src') ||
                    img.getAttribute('data-lazy-src')
                );
            };

            const getAuthor = (root) => {
                const author = root.querySelector("div.author-name, .author, [class*=author], .byline, [class*=byline], a[href*='/author/']");
                return cleanText(author && author.textContent);
            };

            const results = [];
            const rawCards = [...document.querySelectorAll('section.category-news article.article, article.article, div.category-inner-wrapper')];

            // Derive page category from visible nav/header text instead of hardcoding.
            const pageCategory = (() => {
                const preferred = document.querySelector("a[href='https://ekantipur.com/entertainment']");
                const preferredText = cleanText(preferred && preferred.textContent);
                if (preferredText) return preferredText;

                const heading = [...document.querySelectorAll('h1, h2, .category-name, nav a')]
                    .map(el => cleanText(el && el.textContent))
                    .find(txt => txt && txt.includes('मनोरञ्जन'));
                return heading || null;
            })();

            for (const card of rawCards) {
                const titleAnchor = card.querySelector('div.article-heading a, div.category-description a, h1 a, h2 a, h3 a, a');
                const headingText = cleanText(
                    (card.querySelector('div.article-heading') && card.querySelector('div.article-heading').textContent) ||
                    (card.querySelector('div.category-description') && card.querySelector('div.category-description').textContent)
                );
                const title = cleanText((titleAnchor && titleAnchor.textContent) || headingText);
                if (!title || title.length < 3) continue;

                const url = abs(titleAnchor ? (titleAnchor.getAttribute('href') || titleAnchor.href) : null);
                const image_url = getImage(card);
                const author = getAuthor(card);
                const category = pageCategory;

                results.push({
                    title,
                    image_url,
                    category,
                    author,
                    url,
                });
            }

            const seen = new Set();
            const deduped = [];
            for (const item of results) {
                const key = item.url || item.title;
                if (!key || seen.has(key)) continue;
                seen.add(key);
                deduped.push(item);
            }

            return deduped;
        }
        """
    )


# Function D: extract top five entertainment cards.
def extract_top_five_entertainment_cards(page: Page) -> list[dict[str, Any]]:
    items = _extract_entertainment_cards_js(page)

    normalized: list[dict[str, Any]] = []
    for item in items:
        title = clean_text(item.get("title"))
        if not title:
            continue

        normalized.append(
            {
                "title": title,
                "image_url": make_abs_url(clean_text(item.get("image_url"))),
                "category": clean_text(item.get("category")),
                "author": clean_text(item.get("author")),
            }
        )

        if len(normalized) == 5:
            break

    if len(normalized) < 5:
        raise RuntimeError(
            f"Expected 5 entertainment articles, found only {len(normalized)}."
        )

    return normalized


def _extract_cartoon_from_homepage(page: Page) -> dict[str, Any] | None:
    cartoon = page.evaluate(
        """
        () => {
            const labels = ['व्यंग्यचित्र', 'कार्टुन', 'सम्पादकीय कार्टुन'];
            const genericTitles = new Set(labels);

            const cleanText = (v) => {
                if (v == null) return null;
                v = (v + '').replace(/\\s+/g, ' ').trim();
                return v || null;
            };

            const abs = (u) => {
                if (!u) return null;
                try { return new URL(u, location.origin).href; } catch { return u; }
            };

            const marker = [...document.querySelectorAll('h1,h2,h3,h4,a,span,div')]
                .find(el => labels.some(l => (el.textContent || '').includes(l)));
            if (!marker) return null;

            const section = marker.closest('section, article, div') || marker;
            const titleEl = section.querySelector('a, h1, h2, h3, h4');
            const imgEl = section.querySelector('img');
            const authorEl = section.querySelector('.author-name, .author, .byline, [class*=author], [class*=byline]');

            const title = cleanText(titleEl && titleEl.textContent);
            if (!title || genericTitles.has(title)) return null;

            return {
                title,
                image_url: abs(
                    imgEl && (
                        imgEl.getAttribute('src') ||
                        imgEl.getAttribute('data-src') ||
                        imgEl.getAttribute('data-lazy-src')
                    )
                ),
                author: cleanText(authorEl && authorEl.textContent),
            };
        }
        """
    )

    if not cartoon or not isinstance(cartoon, dict):
        return None
    if not clean_text(cartoon.get("title")):
        return None
    return {
        "title": clean_text(cartoon.get("title")),
        "image_url": make_abs_url(clean_text(cartoon.get("image_url"))),
        "author": clean_text(cartoon.get("author")),
    }


# Function E: extract cartoon object.
def extract_cartoon_object(page: Page) -> dict[str, Any]:
    # Try homepage section first to align with assignment intent.
    cartoon_from_home = _extract_cartoon_from_homepage(page)
    if cartoon_from_home:
        return cartoon_from_home

    # Fallback to the dedicated cartoon listing route.
    page.goto(CARTOON_URL, wait_until="domcontentloaded", timeout=120000)
    page.wait_for_timeout(2500)
    page.wait_for_selector(".cartoon-wrapper, a[href*='thumb.php']", timeout=30000)

    cartoon = page.evaluate(
        """
        () => {
            const genericTitles = new Set(['व्यंग्यचित्र', 'कार्टुन', 'सम्पादकीय कार्टुन']);

            const cleanText = (v) => {
                if (v == null) return null;
                v = (v + '').replace(/\\s+/g, ' ').trim();
                return v || null;
            };

            const abs = (u) => {
                if (!u) return null;
                try { return new URL(u, location.origin).href; } catch { return u; }
            };

            const cards = [...document.querySelectorAll('.cartoon-wrapper')].slice(0, 8);
            for (const card of cards) {
                const titleEl = card.querySelector('.cartoon-description, .cartoon-description a, a, h1, h2, h3');
                const imgEl = card.querySelector('.cartoon-image img, img');
                const authorEl = card.querySelector('.author-name, .author, .byline, [class*=author], [class*=byline]');

                const title = cleanText(
                    (card.querySelector('.cartoon-description') && card.querySelector('.cartoon-description').textContent) ||
                    (titleEl && titleEl.textContent)
                );
                if (!title || genericTitles.has(title)) continue;

                return {
                    title,
                    image_url: abs(
                        imgEl && (
                            imgEl.getAttribute('src') ||
                            imgEl.getAttribute('data-src') ||
                            imgEl.getAttribute('data-lazy-src')
                        )
                    ),
                    author: cleanText(authorEl && authorEl.textContent),
                };
            }

            const imageAnchors = [...document.querySelectorAll("a[href*='thumb.php'], a[href*='uploads/source/news/kantipur/2022/third-party/']")];
            for (const anchor of imageAnchors) {
                const href = abs(anchor.getAttribute('href') || anchor.href);
                if (!href) continue;

                const row = anchor.closest('article, li, div, section') || anchor.parentElement || anchor;
                const titleCandidates = [...row.querySelectorAll('h1, h2, h3, h4, .cartoon-description, a')]
                    .map(el => cleanText(el && el.textContent))
                    .filter(Boolean)
                    .filter(t => !genericTitles.has(t));

                let title = titleCandidates.find(t => t && t.length >= 3 && !t.includes('आज प्रकाशित')) || null;
                if (!title) {
                    const rowText = cleanText(row && row.textContent);
                    if (rowText && !genericTitles.has(rowText)) {
                        title = rowText.split(/\\n+/).map(s => cleanText(s)).filter(Boolean).find(Boolean) || null;
                    }
                }
                if (!title) continue;

                let author = cleanText(
                    (row.querySelector('.author-name, .author, .byline, [class*=author], [class*=byline]') || {}).textContent
                );
                if (!author && title.includes(' - ')) {
                    author = cleanText(title.split(' - ').slice(-1)[0]);
                }

                return {
                    title,
                    image_url: href,
                    author,
                };
            }

            return { title: null, image_url: null, author: null };
        }
        """
    )

    return {
        "title": clean_text(cartoon.get("title")) if isinstance(cartoon, dict) else None,
        "image_url": make_abs_url(clean_text(cartoon.get("image_url")) if isinstance(cartoon, dict) else None),
        "author": clean_text(cartoon.get("author")) if isinstance(cartoon, dict) else None,
    }


# Function F: write JSON to output file with UTF-8 and ensure_ascii=False.
def write_output_json(payload: dict[str, Any], output_path: Path) -> None:
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def run_phase_milestones(page: Page) -> None:
    # Milestone 2: homepage load.
    load_homepage(page)
    print("Milestone 2 complete: Homepage loaded.")

    # Milestone 3: Entertainment navigation.
    navigate_to_entertainment(page)
    print("Milestone 3 complete: Entertainment page reached.")

    # Milestone 4: One-card extraction sanity check.
    first_card = extract_top_five_entertainment_cards(page)[0]
    print(f"Milestone 4 complete: First card title -> {first_card['title']}")


def main() -> None:
    output_path = Path("output.json")
    payload = build_empty_payload()
    headless = os.getenv("HEADLESS", "false").lower() in {"1", "true", "yes"}

    with sync_playwright() as playwright:
        browser: Browser | None = None
        try:
            # Milestone 1: browser launch only, then continue with active page.
            browser, page = launch_browser_and_page_setup(playwright, headless=headless)
            print("Milestone 1 complete: Browser launched.")

            run_phase_milestones(page)

            # Milestone 5 + 6: top five with null-safe author handling.
            entertainment = extract_top_five_entertainment_cards(page)
            payload["entertainment_news"] = entertainment

            # Milestone 7: cartoon extraction.
            page.goto(BASE_URL, wait_until="domcontentloaded", timeout=120000)
            page.wait_for_timeout(2000)
            payload["cartoon_of_the_day"] = extract_cartoon_object(page)

            # Milestone 8: write JSON file.
            write_output_json(payload, output_path)
            print("Milestone 8 complete: output.json written.")

        except Exception as exc:
            # Fatal errors are surfaced clearly for easier debugging.
            print(f"Fatal error during scraping workflow: {exc}")
            raise
        finally:
            if browser is not None:
                browser.close()

    print(
        "Done: "
        f"entertainment_news={len(payload['entertainment_news'])}, "
        f"cartoon_title={'set' if payload['cartoon_of_the_day']['title'] else 'missing'}"
    )


if __name__ == "__main__":
    main()
