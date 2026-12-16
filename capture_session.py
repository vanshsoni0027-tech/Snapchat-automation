"""Interactive helper to capture a long-lived non-DBSC Snapchat session into state.json."""

import json
import os
from playwright.sync_api import sync_playwright
from config import SESSION_FILE

CHROME_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


def capture_session(timeout_seconds: int = 600) -> None:
    """Opens a visible Chromium window (with DBSC disabled) and saves state.json once logged in."""
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-features=DeviceBoundSessionCredentials,BoundSessionCredentials",
                "--no-sandbox",
            ],
            ignore_default_args=["--enable-automation"],
        )
        context = browser.new_context(
            user_agent=CHROME_USER_AGENT,
            viewport={"width": 1280, "height": 900},
            locale="en-US",
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        page = context.new_page()

        print("[*] Opening https://my.snapchat.com/ ...")
        print("[*] Please complete Snapchat login (and any OTP/CAPTCHA) in the opened browser window.")
        page.goto("https://my.snapchat.com/", wait_until="domcontentloaded", timeout=60000)

        portal_ready = False
        for _ in range(timeout_seconds):
            try:
                if page.locator('input[type="file"]').count() > 0:
                    portal_ready = True
                    page.wait_for_timeout(3000)
                    break
            except Exception:
                pass
            page.wait_for_timeout(1000)

        if not portal_ready:
            browser.close()
            raise RuntimeError(f"Timed out after {timeout_seconds}s waiting for Creator Portal login.")

        # Populate sc-sso-auth-ticket in accounts.snapchat.com localStorage cleanly
        page.goto("https://accounts.snapchat.com/", wait_until="domcontentloaded", timeout=40000)
        for _ in range(15):
            page.wait_for_timeout(1000)
            try:
                if page.evaluate("() => Boolean(localStorage.getItem('sc-sso-auth-ticket'))"):
                    break
            except Exception:
                pass

        state_data = context.storage_state()
        browser.close()

    has_auth = any("auth-session" in c.get("name", "") for c in state_data.get("cookies", []))
    if not has_auth:
        raise RuntimeError("Captured state is missing __Host-sc-a-auth-session cookie.")

    has_dbsc = any("dbsc" in c.get("name", "") for c in state_data.get("cookies", []))
    tmp_path = f"{SESSION_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state_data, f, indent=2)
    os.replace(tmp_path, SESSION_FILE)
    print(f"[+] Saved fresh Snapchat session to {SESSION_FILE} (dbsc={has_dbsc})")


if __name__ == "__main__":
    capture_session()
