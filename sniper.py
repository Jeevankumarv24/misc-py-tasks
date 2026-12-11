import json
import os
import re
import time
import requests
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
PINCODE = "500090"
STATE_FILE = "seen_sniper.json"

TARGET_URLS = [
    "https://www.firstcry.com/hot-wheels/hot-wheels-die-cast-toy-car-subaru-176-250-impreza-wrx-free-wheel-model-blue/24247506/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-free-wheel-die-cast-1983-porsche-928s-171-250-toy-car-black/23074617/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-160-250-lotus-sport-elise-die-cat-free-wheel-toy-car-orange/23351190/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-17-audi-rs-6-avant-66-250-die-cast-toy-car-grey/23075645/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-ferrari-sf90-stradale-41-250-die-cast-toy-car-black/23075648/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-dino-206-gt-150-250-die-cast-toy-car-red/23075650/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-nissan-maxima-drift-car-die-cast-free-wheel-toy-car-black/24503901/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-bmw-m3-wagon-die-cast-free-wheel-toy-car-blue-and-gold/24514773/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-car-culture-team-transport-97-porsche-911-gt3-r992-with-fleet-flyer-transport-truck-in-light-green/24854850/product-detail",
    "https://www.firstcry.com/hot-wheels/hotwheels-car-culture-deutscland-design-audit-rs-6-avant-die-cast-model-blue-2-5/24961441/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-nissan-skyline-gt-rbnr34-die-cast-car-from-hw-j-importss-series-199-250-black/25045161/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-porsche-911-gt3-rs-die-cast-model-cyan/25045656/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-bmw-m4-gt3-die-cast-car-hw-starting-grid--73-250-black/25053204/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-premium-car-culture-cyberpunk-2077-2-pack-die-cast-models-of-the-porsche-930-and-quadra-turbo-r-v-tech-,-die-cast-free-wheel-models-golden/25079681/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-ferrari-308-gts-die-cast-carferrari-series-33-250-red/25052440/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-nissan-skyline-ht-2000gt-x-244-250-toy-car-black/24776061/product-detail",
    "https://www.firstcry.com/hot-wheels/hot-wheels-dino-206-gt-150-250-die-cast-toy-car-yellow/24776065/product-detail",
]

LOOPS = 4          # 4 checks per 5-minute workflow run (~1 check every 60s)
INTERVAL_SEC = 60  # Seconds between each pass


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
                check_btn.click(timeout=4000)
                page.wait_for_timeout(1500)
                print(f"PIN code set to {pincode}")
    except Exception as e:
        print(f"PIN setup skipped: {e}")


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


def check_product_in_stock(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=25000)
    page.wait_for_timeout(1500)

    body_text = page.locator("body").inner_text().upper()
    title = (page.title() or url).split("|")[0].strip()

    if any(x in body_text for x in ["OUT OF STOCK", "NOTIFY ME", "CURRENTLY UNAVAILABLE", "NO PRODUCT FOUND"]):
        return False, title, 0

    if "ADD TO CART" in body_text or "BUY NOW" in body_text:
        html = page.content()
        stock_count = extract_rqty_from_html(html, url)
        return True, title, stock_count

    return False, title, 0


def run_sniper():
    previously_seen = load_seen()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        # Block images, media, and fonts for ultra-fast page loads
        page.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in ["image", "media", "font"]
            else route.continue_(),
        )

        # Set PIN code once on the first URL
        if TARGET_URLS:
            try:
                page.goto(TARGET_URLS[0], wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(1500)
                set_pincode(page, PINCODE)
            except Exception as e:
                print(f"Initial load error: {e}")

        for loop_idx in range(1, LOOPS + 1):
            loop_start = time.time()
            currently_in_stock = set()
            print(f"--- Pass {loop_idx}/{LOOPS} ---")

            for url in TARGET_URLS:
                try:
                    in_stock, title, stock_count = check_product_in_stock(page, url)
                    stock_label = str(stock_count) if stock_count is not None else "Available (Count hidden)"
                    status = f"IN STOCK ({stock_label})" if in_stock else "OOS"
                    print(f"[{status}] {title}")

                    if in_stock:
                        currently_in_stock.add(url)
                        if url not in previously_seen:
                            send_telegram(
                                f"🚨 SNIPER ALERT (PIN {PINCODE})!\n\n"
                                f"🏎️ {title}\n"
                                f"📦 Exact Stock: {stock_label}\n"
                                f"🔗 {url}"
                            )
                except Exception as e:
                    print(f"[ERROR] {url}: {e}")

            previously_seen = currently_in_stock
            save_seen(previously_seen)

            if loop_idx < LOOPS:
                elapsed = time.time() - loop_start
                sleep_time = max(5, INTERVAL_SEC - elapsed)
                time.sleep(sleep_time)

        browser.close()


if __name__ == "__main__":
    run_sniper()
