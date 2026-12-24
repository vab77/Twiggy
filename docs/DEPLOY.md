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
read -rsp 'OpenAI API key: ' OPENAI_API_KEY
printf '\nOPENAI_API_KEY=%s\nOPENAI_MODEL=gpt-4o-mini\n' "$OPENAI_API_KEY" >> .env
unset OPENAI_API_KEY
sudo docker compose config --quiet
sudo docker compose up --build -d
sudo docker compose ps
sudo docker compose logs --tail 50 app caddy
```

Supply the bare hostname in `.env`. Compose derives `TWIGGY_PUBLIC_ORIGIN=https://YOUR_HOST`, configures port 8000 internally, and writes `TWIGGY_DB` under `/var/lib/twiggy`. The Docker context includes application sources, static assets, lockfile and the two catalogue JSON files. Caddy preserves the original host, sets forwarded headers, and flushes streaming responses. Uvicorn accepts those headers from the proxy's static private address. The project uses `172.29.42.0/28`. If an existing network uses that subnet, change the subnet, both container addresses and `FORWARDED_ALLOW_IPS` together. [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

Caddy obtains and renews a certificate after DNS resolves to the host and ports 80 and 443 are reachable. Retain the `database`, `certificates`, and `caddy_config` volumes across updates. A single running app instance owns the SQLite volume. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)

OpenAI is required for every normal planning turn. The Compose configuration requires `OPENAI_API_KEY`, defaults `OPENAI_MODEL` to `gpt-4o-mini`, and uses `https://api.openai.com/v1` unless `OPENAI_BASE_URL` is set. Keep the key in the private `.env`; model requests may incur charges.

On a managed build network that uses a private TLS trust anchor, obtain the approved PEM CA bundle from your administrator. The image supports a build-only secret. Run `sudo docker build --secret id=build_ca_bundle,src=/path/to/trusted-ca.pem -t twiggy-app .`, then `sudo docker compose up -d --no-build`. The runtime image excludes the certificate.

## 3. Verify from another network

Run this with your actual HTTPS origin. The checks verify the public TLS route, account issuance, an authenticated cart and user profile, and the MCP authentication boundary. The last command should print **401**.

```bash
read -rp 'Public HTTPS origin: ' ORIGIN
curl -fsS "$ORIGIN/healthz"
TOKEN="$(curl -fsS -X POST "$ORIGIN/api/eval/token" \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
curl -fsS -H "Authorization: Bearer $TOKEN" "$ORIGIN/api/me"
curl -fsS -H "Authorization: Bearer $TOKEN" "$ORIGIN/api/cart"
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/mcp"
unset TOKEN
```

Open the HTTPS site, request a vegetarian dish and confirm the preview. Use the README's MCP client instructions with the same public origin to list tools, preview a cart and place a simulated order. Publish the HTTPS origin and append `/mcp` for the remote MCP URL.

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

To recover, first back up the destination if it has active data. Restoring replaces its database with the selected snapshot, including cart and session state. Set `backup_file` to the intended private backup and run on the target VM. Recheck the public verification steps afterward.

```bash
sudo docker compose stop caddy app
sudo docker compose run --rm --no-deps -T app python -m app.backup restore < "$backup_file" &&
  sudo docker compose up -d
```

Before updating, record the running Git commit and take a database snapshot. Fetch the reviewed release, check it out and run `sudo docker compose up -d --build`. To roll back, return to the earlier commit, restore its compatible snapshot, and rebuild. The pinned application dependency lock and multiarchitecture image digests make each release reproducible.
