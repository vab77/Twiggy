# Publish Twiggy Genie on an Oracle Cloud VM

The supplied Compose project runs one Uvicorn worker behind Caddy. The SQLite volume holds profiles, sessions, conversations, carts and orders. Caddy stores its certificates in a second volume. Allow about 1 GB of free disk space beyond your image, logs and database, and additional free space for backups.

## 1. Create the VM and choose a hostname

1. In your Oracle Cloud Infrastructure home region, open **Compute → Instances → Create instance**. Select an Always Free-eligible Ubuntu 24.04 image, an eligible `VM.Standard.A1.Flex` shape with **1 OCPU and 6 GB RAM**, and the default boot volume. Check the tenancy's current allowances and available capacity before creating it. Oracle can reclaim idle eligible VMs. Keep an off-host database backup. [Oracle Always Free compute and storage](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
2. Select a public subnet with an internet gateway and default route to it. Assign a public IPv4 address and add your SSH public key. In the subnet security list or attached network security group, allow inbound TCP 80 and 443 from the internet, and TCP 22 from your administration IP range. The app uses an internal container port. [OCI Linux instance setup](https://docs.oracle.com/en-us/iaas/Content/GSG/Tasks/launchinginstance.htm)
3. Create a DNS A record pointing your hostname to the VM's public IP. For a free subdomain, sign in to Duck DNS, choose an available name and set its current IPv4 address to the VM address. Update it if you replace the IP. Verify the record with `dig +short YOUR_HOST A`. Publish an AAAA record only when IPv6 routing to this VM works. [Duck DNS](https://www.duckdns.org/)
4. Connect using `ssh -i PRIVATE_KEY_PATH ubuntu@PUBLIC_IP`. Install Docker Engine, Buildx, and the Compose plugin from Docker's official Ubuntu apt repository. Verify `sudo docker version` and `sudo docker compose version`. Use the host firewall and network rules to admit HTTP and HTTPS to this instance. Keep SSH open during firewall changes. [Install Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)

## 2. Configure and start the service

Clone the public submission repository on the VM and change into its root. Use the address of your fork or published project for `PUBLIC_REPO_URL`. Set the hostname to the precise DNS name created above.

```bash
git clone PUBLIC_REPO_URL twiggy
cd twiggy
umask 077
read -rp 'Public DNS hostname: ' TWIGGY_HOST
printf 'TWIGGY_HOST=%s\n' "$TWIGGY_HOST" > .env
sudo docker compose config --quiet
sudo docker compose up --build -d --wait
sudo docker compose ps
sudo docker compose logs --tail 50 app caddy
```

Supply the bare hostname in `.env`. Compose derives `TWIGGY_PUBLIC_ORIGIN=https://YOUR_HOST`, configures port 8000 internally, and writes `TWIGGY_DB` under `/var/lib/twiggy`. The Docker context includes application sources, static assets, lockfile and the two catalogue JSON files. Caddy preserves the original host, sets forwarded headers, and flushes streaming responses. Uvicorn accepts those headers from the proxy's static private address. The project uses `172.29.42.0/28`. If an existing network uses that subnet, change the subnet, both container addresses and `FORWARDED_ALLOW_IPS` together. [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

Caddy obtains and renews a certificate after DNS resolves to the host and ports 80 and 443 are reachable. Retain the `database`, `certificates`, and `caddy_config` volumes across updates. A single running app instance owns the SQLite volume. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)

The service runs without model credentials. To enable model suggestions for unfamiliar food phrasing, set `OPENAI_API_KEY` in the private `.env`. The default model is `gpt-4o-mini` and the default API origin is `https://api.openai.com/v1`. Model requests may incur charges.

On a managed build network that uses a private TLS trust anchor, obtain the approved PEM CA bundle from your administrator. The image supports a build-only secret. Run `sudo docker build --secret id=build_ca_bundle,src=/path/to/trusted-ca.pem -t twiggy-app .`, then `sudo docker compose up -d --no-build`. The runtime image excludes the certificate.

## 3. Verify from another network

Run this with your actual HTTPS origin. The checks verify the public TLS route, account issuance, an authenticated cart and user profile, and the MCP authentication boundary. The last command should print **401**.

```bash
read -rp 'Public HTTPS origin: ' ORIGIN
curl -fsS --retry 6 --retry-all-errors --retry-delay 1 "$ORIGIN/livez"
curl -fsS "$ORIGIN/healthz"
TOKEN="$(curl -fsS -X POST "$ORIGIN/api/eval/token" \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
curl -fsS -H "Authorization: Bearer $TOKEN" "$ORIGIN/api/me"
curl -fsS -H "Authorization: Bearer $TOKEN" "$ORIGIN/api/cart"
curl -fsS -X POST -H "Authorization: Bearer $TOKEN" "$ORIGIN/api/auth/logout"
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/mcp"
unset TOKEN
```

Open the HTTPS site and follow the [judge walkthrough](../README.md#judge-walkthrough). Verify that refining the results keeps the saved diet and allergy limits, the cart preview changes when you double the quantity, and Orders stays empty until confirmation. Use the README's MCP client instructions with the same public origin to list tools, preview a cart and place a simulated order. The submission's MCP URL is the HTTPS origin plus `/mcp`.

From a checkout with the locked dependencies installed, run the direct MCP suite against the deployment before publishing the submission URL:

```bash
.venv/bin/python evals/run_mcp.py --base-url "$ORIGIN"
.venv/bin/python scripts/test_edge.py --base-url "$ORIGIN"
```

### Health and logs

`/livez` checks whether the app responds. The container uses `/healthz` for readiness. It returns 503 when startup is incomplete or the database or catalogue is unavailable. Use the readiness URL for an external HTTPS uptime check so it covers DNS, TLS and the store.

When investigating a failed API or MCP request, look up its `X-Request-ID` in `sudo docker compose logs --since 10m app caddy`. App request logs record the route, status and time to response headers. Per-tool logs record the name, outcome and elapsed time. The app allows 120 MCP POST requests per authenticated user per minute, including session setup. A rate-limited request receives 429 and `Retry-After`. A blocked SQLite operation returns a sanitized storage error. Check recent logs and disk space on the VM if it persists.

## 4. Back up, restore and update

Eval tokens expire after 24 hours. Each new session prunes up to 32 expired disposable accounts and their dependent data, plus up to 128 expired sessions. Registered accounts retain order history. SQLite can reuse freed database pages.

Save a private snapshot on the host. The SQLite backup API includes committed writes in the write-ahead log and validates the staged database before streaming it. Allow temporary space equal to the database size in the app container's `/tmp`. Use `-T` to preserve the binary stream. From the project directory, run the following commands and copy the finished file to secure off-host storage. The snapshot includes personal account and order information.

```bash
umask 077
mkdir -p ~/twiggy-backups
backup_file=~/twiggy-backups/$(date -u +%Y%m%dT%H%M%SZ).sqlite3
sudo docker compose exec -T app python -m app.backup save > "$backup_file.partial" &&
  mv "$backup_file.partial" "$backup_file"
```

To recover, first back up the destination if it has active data. Restoring replaces its database with the selected snapshot, including accounts, carts, order history and chat history. The restore clears existing sessions, checkout previews and pending chat approvals. Users sign in again and request a fresh preview before placing an order. Set `backup_file` to the intended private backup and run on the target VM. Recheck readiness and rerun the MCP suite afterward.

```bash
sudo docker compose stop caddy app
sudo docker compose run --rm --no-deps -T app python -m app.backup restore < "$backup_file" &&
  sudo docker compose up -d --wait
```

Before updating, record the running Git commit and take a database snapshot. Fetch the reviewed release, check it out and run `sudo docker compose up -d --build --wait`. To roll back, return to the earlier commit, restore its compatible snapshot, and rebuild. The pinned application dependency lock and multiarchitecture image digests make each release reproducible.
