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
        expect(page.locator("#nav-kitchen")).to_have_attribute("aria-current", "page")
        expect(page.get_by_role("button", name="See dosa options")).to_be_visible()
        expect(page.get_by_role("textbox", name="Message Genie")).to_be_in_viewport()
        expect(page.locator("#explore")).to_be_hidden()
        if args.screenshots:
            args.screenshots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=args.screenshots / "genie-home.png")
        page.locator("#message").fill("Show something spicy under ₹300")
        page.locator("#send").click()
        expect(page.locator(".assistant .message-body").last).to_contain_text("37 dishes match")
        expect(page.locator(".choice-row")).to_have_count(37)
        expect(page.locator(".choice-select")).to_have_count(37)
        expect(page.get_by_role("button", name="Add to cart", exact=True)).to_have_count(0)
        expect(page.get_by_role("button", name=re.compile(r"Show all \d+"))).to_have_count(0)
        rows = page.locator(".choice-row")
        original = dict(zip(rows.evaluate_all("(nodes) => nodes.map(row => row.value)"),
                            rows.locator(".choice-name").all_text_contents(), strict=True))
        for sort, pattern, descending in [
            ("fastest", r"· (\d+) min", False),
            ("cheapest", r"₹([\d,]+)", False),
            ("rating", r"★ ([\d.]+)", True),
        ]:
            page.get_by_label("Sort by").select_option(sort)
            assert dict(zip(rows.evaluate_all("(nodes) => nodes.map(row => row.value)"),
                            rows.locator(".choice-name").all_text_contents(), strict=True)) == original
            values = [
                float(re.search(pattern, value)[1].replace(",", ""))
                for value in rows.locator(".choice-price").all_text_contents()
            ]
            assert values == sorted(values, reverse=descending)
        page.locator("#new-chat").click()
        expect(page.locator("#messages .message")).to_have_count(0)
        page.locator("#nav-explore").click()
        expect(page.get_by_role("heading", name="Find your next favourite.")).to_be_visible()
        page.locator("#browse-city").select_option("")
        expect(page.locator(".restaurant-card")).to_have_count(120)
        if args.screenshots:
            page.screenshot(path=args.screenshots / "explore.png")
        page.locator("#catalogue-search").fill("R013")
        page.get_by_role("button", name="Search", exact=True).click()
        expect(page.locator(".restaurant-card")).to_have_count(1)
        expect(page.locator("#restaurant-heading")).to_be_focused()
        page.locator(".restaurant-card").click()
        expect(page.locator("#menu-items .menu-item")).to_have_count(25)
        expect(page.locator(".menu-add")).to_have_count(0)
        expect(page.locator("#menu-notice")).to_contain_text("closed")
        page.get_by_role("button", name="Close menu").click()
        page.locator("#catalogue-search").fill("R001")
        page.locator('[data-restaurant-id="R001"]').click()
        expect(page.locator("#menu-items .menu-item")).to_have_count(25)
        page.get_by_role("button", name="Add Mysore Masala Dosa", exact=True).click()
        expect(page.locator("#menu-cart-summary")).to_contain_text("1 item")
        page.locator("#menu-view-cart").click()
        expect(page.locator("#cart-title")).to_be_visible()
        expect(page.locator("#kitchen")).to_be_hidden()
        expect(page.locator("#bag-count")).to_have_text("1 item")
        page.get_by_role("button", name="Decrease Mysore Masala Dosa", exact=True).click()
        expect(page.locator("#bag-count")).to_have_text("0 items")
        expect(page.get_by_role("link", name="Browse restaurants", exact=True)).to_be_visible()
        page.locator("#nav-kitchen").click()
        expect(page.get_by_role("heading", name="Genie chat")).to_be_visible()
        print("All 120 restaurants, menu search, closed-restaurant browsing, and catalogue-to-cart passed.", flush=True)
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
        expect(page.locator("#group-dialog")).not_to_be_visible()
        friend.close()
        chat("Something nice", "?")
        expect(page.locator(".assistant .trace-empty").last).to_have_text("No MCP tool calls")
        chat("Order sushi under ₹500", "alternatives within your current limits")
        summary = page.locator(".assistant .message-body").last
        count = int(re.search(r"I found (\d+) alternatives", summary.inner_text())[1])
        expect(page.locator(".assistant").last.locator(".choice-row")).to_have_count(count)
        expect(page.locator(".assistant").last.locator(".choice-filters")).to_contain_text("Avoid Peanut")
        expect(page.locator("#bag-count")).to_have_text("0 items")
        chat("Start a new search", "What would you like?")
        chat("Show something spicy under ₹600, no peanuts", "dishes match")
        chat("Only under 25 minutes", "dishes match")
        latest = page.locator(".assistant").last
        expect(latest.locator(".choice-filter.updated")).to_contain_text("Within 24 min")
        expect(latest.locator(".choice-filters")).to_contain_text("Spice ≥ 4/5")
        expect(latest.locator(".choice-filters")).to_contain_text("Avoid Peanut")
        latest.get_by_label("Sort by").select_option("cheapest")
        first = latest.locator(".choice-row").first
        dish = first.locator(".choice-name strong").inner_text()
        first.locator(".choice-select").click()
        expect(page.locator(".assistant .message-body").last).to_contain_text(dish)
        expect(page.locator(".assistant .message-body").last).to_contain_text("Shall I place this order?")
        expect(page.locator("#send")).to_be_enabled()
        expect(page.locator("#bag-count")).to_have_text("1 item")
        chat("Make it two", "2 ×")
        expect(page.locator("#bag-count")).to_have_text("2 items")
        preview_trace = page.locator(".assistant").last.locator(".traces")
        expect(preview_trace).to_have_js_property("open", True)
        expect(preview_trace.locator(".trace-tool")).to_have_text(["view_cart", "set_cart_item", "preview_order"])
        expect(preview_trace.locator(".trace-status")).to_have_text(["Completed", "Completed", "Completed"])
        page.locator("#nav-orders").click()
        expect(page.locator("#order-list")).to_contain_text("No orders yet")
        page.locator("#nav-kitchen").click()
        chat("yes", "is placed")
        expect(page.locator(".assistant").last.locator(".trace-tool").first).to_have_text("place_order")
        expect(page.locator("#bag-count")).to_have_text("0 items")
        page.locator("#nav-orders").click()
        expect(page.locator(".order-card")).to_have_count(1)
        expect(page.locator(".order-card")).to_contain_text("2 ×")
        expect(page.locator(".order-card .status")).to_have_text("Accepted", timeout=45000)
        expect(page.locator(".order-progress [aria-current=step]")).to_have_text("Accepted")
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
        assert page.locator("#header-cart").evaluate(
            "(link) => link.getBoundingClientRect().bottom <= window.innerHeight"
        )
        saved_trace = page.locator(".assistant").last.locator(".traces")
        expect(saved_trace).to_have_js_property("open", True)
        expect(saved_trace.locator(".trace-tool")).to_have_text("cancel_order")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        if args.screenshots:
            page.screenshot(path=args.screenshots / "mobile.png", full_page=True)
        assert not errors, errors
        print("Sign-out, login, order persistence and mobile layout passed. No uncaught page errors.")
        browser.close()


if __name__ == "__main__":
    main()
