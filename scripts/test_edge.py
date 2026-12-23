"""Exercise the running app in the installed Microsoft Edge, using disposable browser data."""
import argparse
import re
import secrets
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="msedge", headless=not args.headed)
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(args.base_url)
        expect(page.get_by_role("heading", name="Genie chat")).to_be_visible()
        if args.screenshots:
            args.screenshots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=args.screenshots / "kitchen.png", full_page=True)
        print("Microsoft Edge", browser.version, flush=True)

        def chat(message, expected):
            page.locator("#message").fill(message)
            page.locator("#send").click()
            expect(page.locator(".assistant .message-body").last).to_contain_text(expected, timeout=25000)
            expect(page.locator("#send")).to_be_enabled(timeout=10000)

        page.locator("#profile-button").click()
        page.locator("select[name=diet]").select_option("veg")
        page.get_by_label("Peanut", exact=True).check()
        page.get_by_label("Default budget").fill("1500")
        page.get_by_role("button", name="Save preferences").click()
        expect(page.locator("#profile-dialog")).not_to_be_visible()
        email = f"edge-{secrets.token_hex(8)}@example.test"
        password = secrets.token_urlsafe(20)
        page.locator("#account-button").click()
        page.locator("#tab-signup").click()
        page.get_by_label("Email", exact=True).fill(email)
        page.get_by_label("Password", exact=True).fill(password)
        page.locator("#auth-submit").click()
        expect(page.locator("#account-dialog")).not_to_be_visible()
        page.locator("#voice-language").select_option("hi-IN")
        spoken = page.evaluate(
            "hinglishSpeech('Mysore Masala Dosa from Chaat Hub. Total ₹343 · estimated delivery 30 minutes. Shall I place this order?')"
        )
        assert "Order place kar doon?" in spoken
        page.locator("#voice-language").select_option("en-IN")
        page.locator("#group-button").click()
        page.locator("#create-group").click()
        expect(page.locator("#group-current")).to_be_visible()
        invite = page.locator("#group-link").input_value()
        assert "#group=" in invite and "invite=" in invite
        friend = ctx.new_page()
        friend.goto(invite)
        expect(friend.locator("#group-status")).to_contain_text("2 people", timeout=10000)
        friend.locator("#message").fill("order one dosa")
        friend.locator("#send").click()
        expect(friend.locator(".assistant .message-body").last).to_contain_text(
            "Added to the shared cart", timeout=25000
        )
        page.reload()
        expect(page.locator("#bag-count")).to_have_text("1 item", timeout=10000)
        page.locator("#group-button").click()
        page.locator("#end-group").click()
        expect(page.locator("#group-status")).to_be_hidden()
        friend.close()
        chat("Something nice", "?")
        chat("Order one dosa", "Shall I place this order?")
        expect(page.locator("#bag-count")).to_have_text("1 item")
        chat("Make it two", "2 ×")
        expect(page.locator("#bag-count")).to_have_text("2 items")
        page.locator(".traces").last.locator("summary").click()
        expect(page.locator(".traces").last).to_contain_text("Preparing your preview")
        page.locator("#nav-orders").click()
        expect(page.locator("#order-list")).to_contain_text("No orders yet")
        page.locator("#nav-kitchen").click()
        chat("yes", "is placed")
        expect(page.locator("#bag-count")).to_have_text("0 items")
        page.locator("#nav-orders").click()
        expect(page.locator(".order-card")).to_have_count(1)
        expect(page.locator(".order-card")).to_contain_text("2 ×")
        expect(page.locator(".order-card .status")).to_have_text("Accepted", timeout=45000)
        page.locator("#nav-kitchen").click()
        expect(page.locator(".live-order")).to_contain_text("Accepted")
        if args.screenshots:
            page.screenshot(path=args.screenshots / "confirmed.png", full_page=True)
        chat("Cancel my order", re.compile("Cancel order"))
        chat("yes", "cancelled")
        print("Signup, clarification, multi-turn edit, tool trace, preview, consent, SSE status change and cancellation passed.", flush=True)

        page.locator("#account-button").click()
        page.locator("#logout").click()
        expect(page.locator("#account-dialog")).not_to_be_visible()
        page.locator("#account-button").click()
        page.get_by_label("Email", exact=True).fill(email)
        page.get_by_label("Password", exact=True).fill(password)
        page.locator("#auth-submit").click()
        expect(page.locator("#account-dialog")).not_to_be_visible()
        page.locator("#nav-orders").click()
        expect(page.locator(".order-card")).to_contain_text("Cancelled")
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#nav-kitchen").click()
        expect(page.locator("#message")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        if args.screenshots:
            page.screenshot(path=args.screenshots / "mobile.png", full_page=True)
        assert not errors, errors
        print("Sign-out, login, order persistence and mobile layout passed. No uncaught page errors.")
        browser.close()


if __name__ == "__main__":
    main()
