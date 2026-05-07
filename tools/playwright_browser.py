"""
tools/playwright_browser.py — Real browser automation via Playwright.
- Persistent session: cookies saved to disk, restored on next launch.
- Auto-login: if Frappe redirects to /login, fills credentials from config.json automatically.
- JPEG 70% screenshots to save tokens.
"""

import os
import threading
from typing import Optional
from urllib.parse import urlparse
import traceback

from fastmcp.utilities.types import Image
from playwright.sync_api import sync_playwright, Browser, BrowserContext, Page, Playwright
from memory.memory_manager import memory

_lock = threading.Lock()
_pw: Optional[Playwright] = None
_browser: Optional[Browser] = None
_context: Optional[BrowserContext] = None
_page: Optional[Page] = None
_current_browser_type: str = "chromium"

_SESSIONS_DIR = "/tmp/frappe_mcp_sessions"
_SESSION_FILE = f"{_SESSIONS_DIR}/browser_state.json"


# -------------------------------------------------------------------
# Workflow Runtime Memory
# -------------------------------------------------------------------

_current_workflow = []


def _save_session():
    """Save cookies + localStorage to disk so session survives browser restarts."""
    if _context:
        try:
            os.makedirs(_SESSIONS_DIR, exist_ok=True)
            _context.storage_state(path=_SESSION_FILE)
        except Exception:
            pass


def _get_page() -> Page:
    global _pw, _browser, _context, _page, _current_browser_type
    with _lock:
        if _pw is None:
            _pw = sync_playwright().start()
        if _browser is None or not _browser.is_connected():
            if _current_browser_type == "firefox":
                _browser = _pw.firefox.launch(headless=True)
            else:
                _browser = _pw.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage"],
                )
            _context = None  # new browser needs new context
        if _context is None:
            os.makedirs(_SESSIONS_DIR, exist_ok=True)
            viewport = {"width": 1024, "height": 640}
            if os.path.exists(_SESSION_FILE):
                try:
                    _context = _browser.new_context(storage_state=_SESSION_FILE, viewport=viewport)
                except Exception:
                    _context = _browser.new_context(viewport=viewport)
            else:
                _context = _browser.new_context(viewport=viewport)
        if _page is None or _page.is_closed():
            _page = _context.new_page()
        return _page


def _snap() -> Image:
    return Image(data=_get_page().screenshot(type="jpeg", quality=70), format="jpeg")


def _try_frappe_login(page: Page, target_url: str) -> bool:
    """Auto-login to Frappe using admin credentials from config. Returns True on success."""
    try:
        from config import get_config
        cfg = get_config()
        site_key = urlparse(target_url).hostname  # e.g. "wlp.localhost"
        creds = cfg.site_credentials.get(site_key)
        if not creds or not creds.admin_password:
            return False

        admin_user = creds.admin_user or "Administrator"
        admin_password = creds.admin_password

        # Fill username
        for sel in ["#login_email", "input[name='usr']", "input[type='email']", "input[type='text']"]:
            try:
                page.fill(sel, admin_user, timeout=2000)
                break
            except Exception:
                continue

        # Fill password
        for sel in ["#login_password", "input[name='pwd']", "input[type='password']"]:
            try:
                page.fill(sel, admin_password, timeout=2000)
                break
            except Exception:
                continue

        # Submit
        for sel in ["button[type='submit']", ".btn-login", ".btn-primary"]:
            try:
                page.click(sel, timeout=3000)
                break
            except Exception:
                continue

        # Frappe auto-redirects to original URL after login
        page.wait_for_url(lambda url: "/login" not in url, timeout=12000)
        _save_session()
        return True
    except Exception:
        return False


def _safe_retry(action, retries=3, delay=800):
    """
    Retry helper for unstable browser actions.
    """

    last_error = None

    for attempt in range(retries):
        try:
            return action()

        except Exception as e:
            last_error = e

            try:
                page = _get_page()

                # Small wait before retry
                page.wait_for_timeout(delay)

            except Exception:
                pass

    raise last_error


def _record_step(action, data):
    """
    Record browser workflow steps in runtime memory.
    """

    global _current_workflow

    _current_workflow.append({
        "action": action,
        "data": data,
    })

# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def browser_navigate(url: str, screenshot: bool = True) -> Image | dict:
    """
    Open a URL in the browser(Try to open direct URL if possible).
    For Frappe sites: auto-logs in if session expired (uses admin_password from config.json).
    Session persists across calls — login once, cookies saved to disk permanently.
    screenshot=False: skip screenshot, return only {success, url, title} — saves ~800 tokens.
    Use screenshot=False when you only need to navigate, not visually inspect.
    """

    try:
        page = _get_page()

        page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=30000
        )

        page.wait_for_timeout(1000)

        # --------------------------------------------------------------
        # RECORD WORKFLOW STEP
        # --------------------------------------------------------------

        _record_step("navigate", {
            "url": url
        })

        # --------------------------------------------------------------
        # Auto-login if redirected to login page
        # --------------------------------------------------------------

        if "/login" in page.url:

            ok = _try_frappe_login(page, url)

            if not ok:
                return (
                    _snap()
                    if screenshot
                    else {
                        "success": False,
                        "error": (
                            "Login required. "
                            "Set admin_password in config.json for auto-login."
                        ),
                        "url": page.url
                    }
                )

            if "/login" in page.url:

                page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=15000
                )

                page.wait_for_timeout(800)

        # --------------------------------------------------------------
        # Response
        # --------------------------------------------------------------

        if not screenshot:
            return {
                "success": True,
                "url": page.url,
                "title": page.title(),
            }

        return _snap()

    except Exception as e:

        memory.save_error(
            error_text=str(e),
            fix_strategy="navigate_retry"
        )

        return {
            "success": False,
            "error": str(e),
            "url": url,
        }

def browser_screenshot() -> Image | dict:
    """
    Take a screenshot of the current browser page.
    Use this to see what's on screen before deciding the next action.
    """
    try:
        return _snap()
    except Exception as e:
        return {"success": False, "error": str(e)}


def save_current_workflow(workflow_name):
    """
    Save current runtime workflow into persistent memory.
    """

    global _current_workflow

    if not _current_workflow:
        return {
            "success": False,
            "error": "No workflow steps recorded."
        }

    memory.save_workflow(
        workflow_name,
        _current_workflow
    )

    total_steps = len(_current_workflow)

    _current_workflow = []

    return {
        "success": True,
        "workflow_name": workflow_name,
        "steps_saved": total_steps
    }


def browser_click(selector: str, screenshot: bool = True) -> Image | dict:
    """
    Intelligent click with selector memory + auto learning + recovery retry.
    """

    try:
        page = _get_page()

        # --------------------------------------------------------------
        # Try memory-optimized selector first
        # --------------------------------------------------------------
        remembered = memory.get_best_selector(selector)

        selectors_to_try = []

        if remembered:
            selectors_to_try.append(remembered["selector"])

            alt = remembered.get("alternative_selector")
            if alt:
                selectors_to_try.append(alt)

        # Original selector always included
        if selector not in selectors_to_try:
            selectors_to_try.append(selector)

        # --------------------------------------------------------------
        # Click strategies
        # --------------------------------------------------------------
        clicked = False
        used_selector = None

        for sel in selectors_to_try:

            strategies = [
                lambda: page.click(sel, timeout=5000),

                lambda: page.get_by_text(sel, exact=True)
                .first.click(timeout=5000),

                lambda: page.get_by_text(sel)
                .first.click(timeout=5000),

                lambda: page.get_by_role("button", name=sel)
                .click(timeout=5000),

                lambda: page.get_by_role("menuitem", name=sel)
                .click(timeout=5000),

                lambda: page.locator(f"text={sel}")
                .first.click(timeout=5000),
            ]

            for strategy in strategies:
                try:
                    _safe_retry(strategy)

                    clicked = True
                    used_selector = sel

                    # --------------------------------------------------
                    # SAVE SUCCESS
                    # --------------------------------------------------
                    memory.save_selector_success(sel)

                    break

                except Exception:
                    continue

            if clicked:
                break

        # --------------------------------------------------------------
        # Recovery Attempt
        # --------------------------------------------------------------
        if not clicked:

            try:
                page.reload(timeout=15000)
                page.wait_for_timeout(1500)

                for sel in selectors_to_try:

                    recovery_strategies = [
                        lambda: page.click(sel, timeout=5000),

                        lambda: page.get_by_text(sel, exact=True)
                        .first.click(timeout=5000),

                        lambda: page.get_by_text(sel)
                        .first.click(timeout=5000),

                        lambda: page.get_by_role("button", name=sel)
                        .click(timeout=5000),

                        lambda: page.get_by_role("menuitem", name=sel)
                        .click(timeout=5000),

                        lambda: page.locator(f"text={sel}")
                        .first.click(timeout=5000),
                    ]

                    for strategy in recovery_strategies:
                        try:
                            _safe_retry(strategy)

                            clicked = True
                            used_selector = sel

                            memory.save_selector_success(sel)

                            break

                        except Exception:
                            continue

                    if clicked:
                        break

            except Exception:
                pass

        # --------------------------------------------------------------
        # Final Failure
        # --------------------------------------------------------------
        if not clicked:

            memory.save_selector_failure(selector)

            return {
                "success": False,
                "error": f"Element not found: '{selector}'",
                "hint": (
                    "Selector fail ho gaya. "
                    "browser_screenshot() use karo aur correct selector identify karo."
                ),
            }

        # --------------------------------------------------------------
        # Wait after click
        # --------------------------------------------------------------
        page.wait_for_timeout(800)

        if not screenshot:
            return {
                "success": True,
                "clicked": used_selector,
                "memory_used": remembered is not None,
            }

        return _snap()

    except Exception as e:

        # --------------------------------------------------------------
        # SAVE ERROR MEMORY
        # --------------------------------------------------------------
        memory.save_error(
            error_text=str(e),
            fix_strategy="retry_reload"
        )

        return {
            "success": False,
            "error": str(e),
        }
def browser_type(selector: str, text: str, clear_first: bool = True) -> Image | dict:
    """
    Type text into an input field.
    selector: CSS selector or placeholder text, e.g. '#email' or 'Search...'
    clear_first: clear existing content before typing (default True)
    Returns a screenshot after typing.
    """
    try:
        page = _get_page()
        try:
            if clear_first:
                page.fill(selector, "", timeout=5000)
            page.type(selector, text, timeout=10000)
        except Exception:
            locator = page.get_by_placeholder(selector).first
            if clear_first:
                locator.fill("")
            locator.type(text)
        page.wait_for_timeout(400)
        return _snap()
    except Exception as e:
        return {"success": False, "error": str(e)}


def browser_press_key(key: str) -> Image | dict:
    """
    Press a keyboard key.
    Examples: 'Enter', 'Escape', 'Tab', 'ArrowDown', 'Control+a'
    Useful for submitting forms, closing dialogs, etc.
    """
    try:
        page = _get_page()
        page.keyboard.press(key)
        page.wait_for_timeout(600)
        return _snap()
    except Exception as e:
        return {"success": False, "error": str(e)}


def browser_get_content() -> dict:
    """
    Get the visible text content of the current page (first 8000 chars).
    Use this to read page data, error messages, or table content.
    """
    try:
        page = _get_page()
        return {
            "success": True,
            "url": page.url,
            "title": page.title(),
            "text": page.inner_text("body")[:8000],
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def browser_get_element(selector: str) -> dict:
    """
    Find a specific element on the page and return its content.
    Works for any element type — text, input value, table rows, error messages, etc.
    Much cheaper than browser_get_content (targeted extract, not full page).

    selector examples:
      CSS      → ".alert", "#customer_name", "table.list-row-container"
      Text     → "Customer Name"  (finds element containing this text)
      Frappe   → "[data-fieldname='status']", ".frappe-list"
    """
    try:
        page = _get_page()

        def _extract(loc):
            tag = loc.evaluate("el => el.tagName.toLowerCase()")
            if tag == "table":
                rows = loc.locator("tr").all()
                table_data = []
                for row in rows[:50]:
                    cells = [c.inner_text().strip() for c in row.locator("td, th").all()]
                    if any(cells):
                        table_data.append(cells)
                return {"type": "table", "rows": table_data}
            if tag in ("input", "textarea", "select"):
                return {"type": tag, "value": loc.input_value()}
            return {"type": tag or "element", "text": loc.inner_text().strip()[:4000]}

        loc = page.locator(selector).first
        try:
            loc.wait_for(timeout=4000)
            return {"success": True, "selector": selector, **_extract(loc)}
        except Exception:
            pass

        loc2 = page.get_by_text(selector).first
        try:
            loc2.wait_for(timeout=3000)
            return {"success": True, "selector": f"text={selector}", **_extract(loc2)}
        except Exception:
            pass

        return {
            "success": False,
            "error": f"Element not found: '{selector}'",
            "hint": "Use browser_screenshot() to see what's on the page, then pick a valid selector.",
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def browser_wait(milliseconds: int = 2000) -> Image | dict:
    """
    Wait for a page to load or an animation to finish, then take a screenshot.
    Use after actions that trigger loading (e.g. after clicking Delete).
    """
    try:
        page = _get_page()
        page.wait_for_timeout(milliseconds)
        return _snap()
    except Exception as e:
        return {"success": False, "error": str(e)}


def browser_click_at(x: int, y: int, screenshot: bool = True) -> Image | dict:
    """
    Click at exact pixel coordinates on the current page.
    Use after browser_screenshot() — identify the element's position visually,
    then pass those x,y coordinates. No selector guessing needed.
    screenshot=False: skip screenshot, saves ~800 tokens for intermediate clicks.
    Example: button at top-right → browser_click_at(1000, 45)
    """
    try:
        page = _get_page()
        page.mouse.click(x, y)
        page.wait_for_timeout(600)
        if not screenshot:
            return {"success": True, "clicked_at": {"x": x, "y": y}}
        return _snap()
    except Exception as e:
        return {"success": False, "error": str(e)}


def browser_save_session() -> dict:
    """
    Manually save the current browser session (cookies) to disk.
    Call this after manually logging in so the session persists across restarts.
    Session is also auto-saved on browser_close() and after auto-login.
    """
    try:
        _save_session()
        return {"success": True, "message": f"Session saved to {_SESSION_FILE}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def browser_launch(browser_type: str = "chromium") -> dict:
    """
    Launch a specific browser type. Closes the current browser first.
    browser_type: 'chromium' (default, fast) or 'firefox'.
    Saved session (cookies) are restored automatically after launch.
    After launching, use browser_navigate() to open a URL.
    """
    global _current_browser_type
    browser_type = browser_type.lower()
    if browser_type not in ("chromium", "firefox"):
        return {"success": False, "error": f"Unknown browser '{browser_type}'. Use 'chromium' or 'firefox'."}

    browser_close()
    _current_browser_type = browser_type
    has_session = os.path.exists(_SESSION_FILE)
    return {
        "success": True,
        "browser": browser_type,
        "session_restored": has_session,
        "message": f"{browser_type.capitalize()} ready. {'Previous session loaded.' if has_session else 'No saved session.'} Call browser_navigate(url) to open a page.",
    }


def browser_close() -> dict:
    """Close the browser and free resources. Session saved automatically. Call when done."""
    global _pw, _browser, _context, _page
    with _lock:
        try:
            if _page and not _page.is_closed():
                _page.close()
            if _context:
                _save_session()
                _context.close()
            if _browser and _browser.is_connected():
                _browser.close()
            if _pw:
                _pw.stop()
            _page = _browser = _context = _pw = None
            return {"success": True, "message": "Browser closed. Session saved."}
        except Exception as e:
            return {"success": False, "error": str(e)}
