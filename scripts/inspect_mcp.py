"""Run the official MCP Inspector CLI against a disposable user, without printing credentials."""
import argparse
import json
import subprocess

import httpx


REQUIRED_TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
    "place_order", "track_order", "cancel_order",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--inspector", help="Use an existing mcp-inspector executable")
    args = parser.parse_args()
    url = args.base_url.rstrip("/")
    response = httpx.post(url + "/api/eval/token", json={
        "city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500,
    })
    response.raise_for_status()
    token = response.json()["token"]
    header = "Authorization: Bearer " + token
    cli = [args.inspector] if args.inspector else ["npx", "--yes", "@modelcontextprotocol/inspector@0.21.2"]
    command = [*cli, "--cli", url + "/mcp", "--transport", "http", "--header", header]

    def invoke(*flags):
        result = subprocess.run([*command, *flags], capture_output=True, text=True, timeout=90)
        if result.returncode:
            raise RuntimeError("Inspector call failed: " + (result.stderr or result.stdout).replace(token, "[redacted]")[-500:])
        return json.loads(result.stdout)

    def call(name, **arguments):
        flags = ["--method", "tools/call", "--tool-name", name]
        for key, value in arguments.items():
            flags.extend(["--tool-arg", f"{key}={value}"])
        return invoke(*flags)

    try:
        assert httpx.get(url + "/mcp").status_code == 401
        tools = {tool["name"]: tool for tool in invoke("--method", "tools/list")["tools"]}
        assert REQUIRED_TOOLS <= tools.keys()
        for tool in tools.values():
            assert tool["inputSchema"]["type"] == "object" and tool["outputSchema"]["properties"]
        print("Inspector discovered", ", ".join(sorted(tools)), flush=True)

        matches = call("search_restaurants", query="dosa")["structuredContent"]["restaurants"]
        assert matches and all(r["is_open"] and r["city"] == "Bengaluru" for r in matches)
        menu = call("get_menu", restaurant_id="R001")["structuredContent"]
        assert any(dish["id"] == "D0001" for dish in menu["dishes"])
        assert call("view_cart")["structuredContent"]["items"] == []
        cart = call("add_to_cart", dish_id="D0001")["structuredContent"]
        preview = call("preview_order")["structuredContent"]
        assert cart["total"] == preview["total"] == 343
        order = call("place_order", confirmation_id=preview["confirmation_id"])["structuredContent"]
        assert order["items"] == preview["items"] and order["total"] == preview["total"]
        assert call("track_order", order_id=order["order_id"])["structuredContent"]["status"] in {"PLACED", "ACCEPTED"}
        assert call("cancel_order", order_id=order["order_id"])["structuredContent"]["status"] == "CANCELLED"
        print("Inspector completed search, menu, cart, preview, simulated checkout, tracking and cancellation.")
    finally:
        httpx.post(url + "/api/auth/logout", headers={"Authorization": header.removeprefix("Authorization: ")})


if __name__ == "__main__":
    main()
