import json
import os
import re
from urllib.parse import urljoin
import requests
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
PINCODE = "500090"
STATE_FILE = "seen.json"

CATALOG_URLS = [
    "https://www.firstcry.com/hotwheels/5/0/113?sort=bestseller&q=autosuggest#sale=5&brandid=113&searchstring=brand@~94@@@1@0@20@0@@@@~7973@@@@@@@@@@@@@@@@&rating=&sort=bestseller&&vi=four&pmonths=&cgen=&skills=&measurement=&material=&curatedcollections=&Color=&Age=&gender=&ser=&premium=&deliverytype=&authors=&book=&character=&collections=&format=&genre=&booklanguage=&publication=&skill=&PageNo=1&scrollPos=654&pview=&tc=201",
]

BRAND_KEYWORDS = [
    "porsche", "ferrari", "lamborghini", "bugatti", "mclaren", "pagani",
    "koenigsegg", "nissan", "skyline", "gt-r", "gtr", "datsun", "mazda",
    "supra", "toyota", "honda", "civic", "bmw", "mercedes", "audi",
    "f1", "formula 1", "williams", "red bull", "mustang", "corvette",
    "car culture", "team transport", "boulevard", "premium", "silver series"
]


def load_seen():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            return set(json.load(f))
    return set()


def save_seen(seen_set):
    with open(STATE_FILE, "w") as f:
        json.dump(sorted(list(seen_set)), f, indent=2)


def send_telegram(message):
    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(
        api_url,
        data={"chat_id": CHAT_ID, "text": message, "disable_web_page_preview": False},
        timeout=15,
    )


def set_pincode(page, pincode):
    try:
        pin_input = page.locator('input[placeholder*="Pin" i]').first
        if pin_input.count() > 0 and pin_input.is_visible():
            pin_input.fill(pincode)
            check_btn = page.get_by_text("CHECK", exact=True).first
            if check_btn.count() > 0:
                check_btn.click(timeout=5000)
                page.wait_for_timeout(2000)
                print(f"PIN code set to {pincode}")
                return
        print("PIN code input not visible on page (continuing anyway)")
    except Exception as e:
        print(f"Could not set PIN code via UI (continuing anyway): {e}")


def load_all_products(page):
    """Scrolls down until no new product cards load (handles infinite scroll + View More)."""
    prev_count = 0
    stagnant_rounds = 0

    for _ in range(30):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1500)

        load_more = page.locator('text=/View More|Load More/i').first
        if load_more.count() > 0 and load_more.is_visible():
            try:
                load_more.click(timeout=3000)
                page.wait_for_timeout(1500)
            except Exception:
                pass

        current_count = page.locator(".list_block").count()
        if current_count == prev_count:
            stagnant_rounds += 1
            if stagnant_rounds >= 3:
                break
        else:
            stagnant_rounds = 0
            prev_count = current_count


def extract_rqty_from_html(html, url):
    """Extracts the exact Rqty for the specific product ID in the URL."""
    pid_match = re.search(r"/(\d+)/product-detail", url)
    if pid_match:
        pid = pid_match.group(1)
        block_match = re.search(rf'"{pid}"\s*:\s*\{{[^}}]*"Rqty"\s*:\s*(\d+)', html)
        if block_match:
            return int(block_match.group(1))
        idx = html.find(f'"{pid}"')
        if idx != -1:
            snippet = html[idx : idx + 2000]
            rqty_match = re.search(r'"Rqty"\s*:\s*(\d+)', snippet)
            if rqty_match:
                return int(rqty_match.group(1))

    fallback = re.search(r'"Rqty"\s*:\s*(\d+)', html)
    if fallback:
        return int(fallback.group(1))
    return None


def fetch_exact_stock(page, url):
    """Opens a product page briefly to extract Rqty from embedded JSON."""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=25000)
        page.wait_for_timeout(1500)
        return extract_rqty_from_html(page.content(), url)
    except Exception as e:
        print(f"Could not fetch stock for {url}: {e}")
        return None


def scan_firstcry():
    currently_in_stock = {}
    previously_seen = load_seen()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        page.goto(CATALOG_URLS[0], wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)
        set_pincode(page, PINCODE)

        for idx, catalog_url in enumerate(CATALOG_URLS):
            try:
                if idx > 0:
                    page.goto(catalog_url, wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(3000)

                load_all_products(page)

                cards = page.locator(".list_block")
                count = cards.count()
                print(f"Found {count} product cards on {catalog_url}")

                for i in range(count):
                    card = cards.nth(i)
                    card_text = card.inner_text().lower()

                    if "out of stock" in card_text or "notify me" in card_text or "sold out" in card_text:
                        continue

                    link_el = card.locator('a[href*="/product-detail"]').first
                    if link_el.count() == 0:
                        continue

                    href = (link_el.get_attribute("href") or "").strip()
                    title = (link_el.get_attribute("title") or link_el.inner_text() or "").strip()
                    if not href:
                        continue

                    full_url = urljoin("https://www.firstcry.com/", href)
                    searchable = f"{title} {full_url}".lower()

                    if any(keyword in searchable for keyword in BRAND_KEYWORDS):
                        currently_in_stock[full_url] = title or "Hot Wheels Match"

            except Exception as e:
                print(f"Error scanning {catalog_url}: {e}")

        new_hits = [
            (url, title)
            for url, title in currently_in_stock.items()
            if url not in previously_seen
        ]

        if new_hits:
            detail_page = context.new_page()
            detail_page.route(
                "**/*",
                lambda route: route.abort()
                if route.request.resource_type in ["image", "media", "font"]
                else route.continue_(),
            )
            for url, title in new_hits:
                stock_count = fetch_exact_stock(detail_page, url)
                stock_label = str(stock_count) if stock_count is not None else "Available (Count hidden)"
                print(f"[NEW HIT | Stock: {stock_label}] {title}")
                send_telegram(
                    f"🚨 Hot Wheels In Stock (PIN {PINCODE})!\n\n"
                    f"🏎️ {title}\n"
                    f"📦 Exact Stock: {stock_label}\n"
                    f"🔗 {url}"
                )

        browser.close()

    save_seen(set(currently_in_stock.keys()))
    print(f"Scan complete. Matches in stock: {len(currently_in_stock)} | New alerts sent: {len(new_hits)}")


if __name__ == "__main__":
    scan_firstcry()
