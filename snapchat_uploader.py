import os
import sys
import time
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright
from config import SESSION_FILE, USER_DATA_DIR

SNAPCHAT_USERNAME = os.environ.get("SNAPCHAT_USERNAME") or "bakchod_nationn"
SNAPCHAT_PASSWORD = os.environ.get("SNAPCHAT_PASSWORD") or "8003402780"
ALLOW_PASSWORD_LOGIN = os.environ.get("ALLOW_PASSWORD_LOGIN", "false").lower() == "true"

class SessionExpiredError(Exception):
    """Raised when Snapchat redirects to login and password login is disabled/blocked to prevent OTP spam."""
    pass

def check_session_exists():
    """Verifies if state.json or persistent profile is present."""
    if os.path.exists(SESSION_FILE) and os.path.getsize(SESSION_FILE) > 100:
        return True
    if os.path.exists(USER_DATA_DIR) and os.listdir(USER_DATA_DIR):
        return True
    return False

def _set_checkbox_state(page, label_text, desired_checked):
    """Ensures a checkbox matching exact accessible label prefix matches desired_checked."""
    cb = page.get_by_role("checkbox", name=label_text).first
    if cb.count() > 0:
        if cb.is_checked() != desired_checked:
            cb.click(force=True)
            page.wait_for_timeout(800)
            if cb.is_checked() != desired_checked:
                # Fallback click on visible card text if underlying input intercepts
                loc = page.locator(f'text="{label_text}"')
                if loc.count() > 0 and loc.first.is_visible():
                    loc.first.click(force=True)
                    page.wait_for_timeout(800)
    else:
        loc = page.locator(f'text="{label_text}"')
        if loc.count() > 0 and loc.first.is_visible() and desired_checked:
            loc.first.click(force=True)
            page.wait_for_timeout(800)

def _is_auth_host(url):
    """Returns True when URL is on Snapchat's auth host (ignoring query string params)."""
    parsed = urlparse((url or "").lower())
    return parsed.netloc == "accounts.snapchat.com" or "/login" in parsed.path


def _is_portal_host(url):
    """Returns True when URL is on Creator Portal host (ignoring query string params)."""
    parsed = urlparse((url or "").lower())
    return parsed.netloc in ("my.snapchat.com", "profile.snapchat.com")


def ensure_logged_in(page, context):
    """Waits for SSO session to load uploader; logs in with ID/password when enabled."""
    for _ in range(25):
        if page.locator('input[type="file"]').count() > 0:
            return
        if _is_auth_host(page.url) and page.locator('input#username, input#accountIdentifier, input[name="accountIdentifier"], input[autocomplete="username"]').count() > 0:
            break
        page.wait_for_timeout(1000)

    if _is_auth_host(page.url) or page.locator('input#username, input#accountIdentifier').count() > 0:
        if not ALLOW_PASSWORD_LOGIN:
            try:
                page.screenshot(path="debug_login_redirect.png")
            except Exception:
                pass
            raise SessionExpiredError(
                "Snapchat session expired / login screen reached (ALLOW_PASSWORD_LOGIN=false). "
                "Aborting without submitting credentials to prevent OTP alerts and preserve state.json."
            )

        print(f"[*] Login page detected. Performing automated authentication for user: {SNAPCHAT_USERNAME}...")
        try:
            user_input = page.locator('input#username, input#accountIdentifier, input[name="accountIdentifier"], input[autocomplete="username"]').first
            user_input.wait_for(state="visible", timeout=20000)
            user_input.fill(SNAPCHAT_USERNAME)
            page.wait_for_timeout(800)
            next_btn = page.locator('button[type="submit"], button:has-text("Next")').first
            if next_btn.is_visible():
                next_btn.click()
                page.wait_for_timeout(2000)

            pw_input = page.locator('input#password, input[name="password"], input[type="password"]').first
            pw_input.wait_for(state="visible", timeout=20000)
            pw_input.fill(SNAPCHAT_PASSWORD)
            page.wait_for_timeout(800)
            sub_btn = page.locator('button[type="submit"], button:has-text("Log In"), button:has-text("Next")').first
            if sub_btn.is_visible():
                sub_btn.click()

            for _ in range(30):
                if page.locator('input[type="file"]').count() > 0:
                    return
                page.wait_for_timeout(1000)

            if not _is_portal_host(page.url):
                page.goto("https://my.snapchat.com/", wait_until="domcontentloaded", timeout=40000)
                for _ in range(20):
                    if page.locator('input[type="file"]').count() > 0:
                        return
                    if _is_auth_host(page.url):
                        break
                    page.wait_for_timeout(1000)
        except Exception as e:
            print(f"[!] Login automation exception: {e}")

        if page.locator('input[type="file"]').count() == 0:
            try:
                page.screenshot(path="debug_login_challenge.png")
                body_snippet = (page.locator("body").inner_text() or "")[:240].replace("\n", " | ")
                print(f"[!] Post-login URL ({page.url}): {body_snippet}")
            except Exception:
                pass
            raise SessionExpiredError("Automated login did not reach Creator Portal (OTP/challenge required).")

def open_uploader_page(playwright_instance, headless=True):
    """Launches browser with saved session."""
    browser = playwright_instance.chromium.launch(
        headless=headless,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--disable-features=DeviceBoundSessionCredentials,BoundSessionCredentials",
            "--no-sandbox",
        ],
        ignore_default_args=["--enable-automation"]
    )
    context = browser.new_context(
        storage_state=SESSION_FILE if os.path.exists(SESSION_FILE) else None,
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        viewport={"width": 1280, "height": 900},
        locale="en-US"
    )
    context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
    page = context.new_page()
    return browser, context, page

def schedule_single_snap(page, media_path, scheduled_dt=None, caption="🔥 #reels #viral #spotlight"):
    """
    Automates uploading a single piece of media on my.snapchat.com.
    - If photo (.jpg, .jpeg, .png): posts ONLY to Public Story ('BC Nation'). Never touches Spotlight.
    - If video (.mp4): posts to BOTH Spotlight and Public Story ('BC Nation').
    """
    print(f"[*] Navigating to Creator Portal (my.snapchat.com)...")
    page.goto("https://my.snapchat.com/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(4000)

    # Check for login redirection
    ensure_logged_in(page, page.context)

    # 1. Wait for file input and attach file
    file_input = page.locator('input[type="file"]')
    file_input.wait_for(state="attached", timeout=35000)
    print(f"[*] Attaching media: {os.path.basename(media_path)}")
    file_input.set_input_files(media_path)

    # 2. Wait for media rendering preview
    page.wait_for_timeout(6000)

    # Determine media type
    is_photo = media_path.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))

    # 3. Destination:
    if is_photo:
        print("[*] Media is PHOTO: Selecting ONLY 'Post to Public Story' (leaving Spotlight untouched)...")
        _set_checkbox_state(page, "Post to Spotlight", False)
        _set_checkbox_state(page, "Post to Public Story", True)
    else:
        print("[*] Media is VIDEO: Selecting BOTH Spotlight and Public Story...")
        _set_checkbox_state(page, "Post to Spotlight", True)
        _set_checkbox_state(page, "Post to Public Story", True)

    # 4. Disable 'Save to a Public Profile' if present
    _set_checkbox_state(page, "Save to a Public Profile", False)

    # 5. Select BC Nation in visible multi-select profile dropdowns (excluding Duration)
    profile_containers = page.locator('.sds-dropdown-input-multiple').all()
    for idx, container in enumerate(profile_containers):
        if container.is_visible():
            if container.locator(':text("BC Nation")').count() > 0:
                continue
            inp = container.locator('input.sds-dropdown-input-selection-search-input').first
            if inp.count() > 0 and inp.is_visible():
                print(f"[*] Selecting BC Nation in profile input {idx + 1}...")
                inp.click(force=True)
                page.wait_for_timeout(600)
                bc_item = page.locator('[role="option"]:has-text("BC Nation"), .sds-select-item:has-text("BC Nation")')
                if bc_item.count() > 0 and bc_item.last.is_visible():
                    bc_item.last.click(force=True)
                else:
                    fallback_item = page.locator('text="BC Nation"').last
                    if fallback_item.count() > 0 and fallback_item.is_visible():
                        fallback_item.click(force=True)
                page.wait_for_timeout(600)
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)

    # 6. Fill caption/description if textarea exists (mainly for video)
    try:
        desc = page.locator('textarea').first
        if desc.is_visible():
            desc.fill(caption)
            page.wait_for_timeout(400)
    except Exception:
        pass

    # 7. Apply Schedule if scheduled_dt is provided
    if scheduled_dt:
        dt_str = scheduled_dt.strftime("%Y-%m-%d %H:%M")
        print(f"[*] Applying schedule time: {dt_str}...")
        schedule_btn = page.locator('button:has-text("Schedule for later"), button:has-text("Schedule")')
        if schedule_btn.count() > 0 and schedule_btn.first.is_visible():
            schedule_btn.first.click(force=True)
            page.wait_for_timeout(1000)

    # 8. Wait for Post / Schedule button to become enabled
    submit_btn = page.locator('button:has-text("Schedule"), button:has-text("Post")').last
    for _ in range(15):
        if submit_btn.is_enabled():
            break
        page.wait_for_timeout(1000)

    if submit_btn.is_enabled():
        btn_label = submit_btn.text_content().strip()
        print(f"[*] Submitting via '{btn_label}' button...")
        submit_btn.scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        submit_btn.click()

        # Check for success confirmation modal
        confirmed = False
        for _ in range(25):
            page.wait_for_timeout(1000)
            success_modal = page.locator(
                'button:has-text("Continue posting"), '
                'button:has-text("View Snaps"), '
                ':text-matches("Success!\\\\s*Your (Snap|post) is (now live|processing)", "i")'
            )
            if success_modal.count() > 0 and success_modal.first.is_visible():
                confirmed = True
                print("[+] Verified: Success confirmation modal appeared!")
                break
            error_toast = page.locator('[role="alert"], .sds-toast--negative')
            if error_toast.count() > 0 and error_toast.first.is_visible():
                err_text = error_toast.first.text_content().strip()
                print(f"[!] Upload Error Toast: {err_text}")
                try:
                    page.screenshot(path="upload_error_debug.png")
                except Exception:
                    pass
                return False

        if not confirmed:
            print("[-] Error: Upload was submitted but success confirmation modal did not appear.")
            try:
                page.screenshot(path="upload_timeout_debug.png")
            except Exception:
                pass
            return False

        return True
    else:
        print("[-] Submit button remained disabled.")
        try:
            page.screenshot(path="upload_disabled_debug.png")
        except Exception:
            pass
        return False
