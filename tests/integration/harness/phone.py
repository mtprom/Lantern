"""A phone: headless Chromium with a Pixel 7 profile, using the add-on's own page by its visible labels."""
import contextlib


def available():
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


@contextlib.contextmanager
def open_page(url, browser_args=()):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--no-proxy-server", *browser_args])
        try:
            page = browser.new_context(**playwright.devices["Pixel 7"]).new_page()
            page.set_default_timeout(15000)
            page.goto(url)
            yield page
        finally:
            browser.close()


def type_code(page, code):
    page.get_by_label("Code shown on the TV").fill(code)
    page.get_by_role("button", name="Continue").click()


def fill_source(page, url, username="", password="", content="Movies"):
    """Paste a whole address, as the page's hint suggests."""
    page.get_by_label("Server address").fill(url)
    page.get_by_label("Server address").blur()
    page.get_by_label("What is in it").select_option(label=content)
    if username:
        page.get_by_label("User name").fill(username)
        page.get_by_label("Password", exact=True).fill(password)


def send(page):
    page.get_by_role("button", name="Add to the TV").click()


def status(page):
    return page.get_by_role("status").inner_text()
