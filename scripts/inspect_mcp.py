"""Run the official MCP Inspector CLI against a disposable user, without printing credentials."""
import argparse
import json
import subprocess

import httpx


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

    try:
        names = sorted(t["name"] for t in invoke("--method", "tools/list")["tools"])
        print("Inspector discovered", ", ".join(names))
        result = invoke("--method", "tools/call", "--tool-name", "get_menu", "--tool-arg", "restaurant_id=R001")
        assert result["structuredContent"]["restaurant"]["id"] == "R001"
        print("Inspector read R001's typed menu.")
    finally:
        httpx.post(url + "/api/auth/logout", headers={"Authorization": header.removeprefix("Authorization: ")})


if __name__ == "__main__":
    main()
