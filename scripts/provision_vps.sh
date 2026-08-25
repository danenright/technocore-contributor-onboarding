#!/usr/bin/env bash
#
# Interactive human-only setup for the Technocore reference VPS.
# Browser purchases and dashboard operations remain under explicit human control.

set -euo pipefail

if [[ -t 1 ]] && command -v tput >/dev/null 2>&1 && [[ "$(tput colors 2>/dev/null || echo 0)" -ge 8 ]]; then
  BOLD=$(tput bold); DIM=$(tput dim); RESET=$(tput sgr0)
  BLUE=$(tput setaf 4); GREEN=$(tput setaf 2); YELLOW=$(tput setaf 3); RED=$(tput setaf 1)
else
  BOLD=""; DIM=""; RESET=""; BLUE=""; GREEN=""; YELLOW=""; RED=""
fi

TOTAL_STAGES=0
TOTAL_MINUTES=0
_STAGE_INDEX=0
_MINUTES_ELAPSED=0
ENV_FILE="${ENV_FILE:-$HOME/.config/technocore-deploy/provision.env}"
WRITTEN_ENV=()
WRITTEN_SECRET=()
SKIPPED=()

_clear() {
  [[ -t 1 ]] || return 0
  if command -v tput >/dev/null 2>&1; then tput clear; else printf '\033[2J\033[3J\033[H'; fi
}

banner() {
  _clear
  printf '\n%s%s  %s%s\n' "$BOLD" "$BLUE" "$1" "$RESET"
  printf '%s  %s stages - about %s minutes%s\n\n' \
    "$DIM" "$TOTAL_STAGES" "$TOTAL_MINUTES" "$RESET"
  printf '%s  You drive each browser purchase and dashboard. The wizard captures only\n' "$DIM"
  printf '  deployment values, writes them to a private local file, and can be resumed.\n'
  printf '  Stop with Ctrl-C at any time.%s\n' "$RESET"
  pause "Ready to start?"
}

stage() {
  _clear
  _STAGE_INDEX=$((_STAGE_INDEX + 1))
  local remaining=$((TOTAL_MINUTES - _MINUTES_ELAPSED))
  (( remaining < 0 )) && remaining=0
  _MINUTES_ELAPSED=$((_MINUTES_ELAPSED + ${2:-0}))
  printf '\n%s%s> Stage %s/%s - %s%s  %s(~%s min left)%s\n' \
    "$BOLD" "$BLUE" "$_STAGE_INDEX" "$TOTAL_STAGES" "$1" "$RESET" "$DIM" "$remaining" "$RESET"
}

say()  { printf '  %s\n' "$1"; }
step() { printf '  %s-%s %s\n' "$BLUE" "$RESET" "$1"; }
note() { printf '  %s%s%s\n' "$DIM" "$1" "$RESET"; }
warn() { printf '  %s[!] %s%s\n' "$YELLOW" "$1" "$RESET"; }

open_url() {
  local url="$1"
  printf '  %s-> opening%s %s\n' "$GREEN" "$RESET" "$url"
  { if   command -v wslview      >/dev/null 2>&1; then wslview "$url"
    elif command -v explorer.exe >/dev/null 2>&1; then explorer.exe "$url"
    elif command -v xdg-open     >/dev/null 2>&1; then xdg-open "$url"
    elif command -v open         >/dev/null 2>&1; then open "$url"
    else warn "could not open a browser - visit manually: $url"; fi
  } >/dev/null 2>&1 || warn "could not open a browser - visit manually: $url"
}

pause() {
  printf '  %s%s%s ' "$DIM" "${1:-Press Enter to continue}" "$RESET"
  read -r _ || true
}

confirm() {
  local reply=""
  printf '  %s[?] %s [y/N] %s' "$YELLOW" "$1" "$RESET"
  read -r reply || true
  [[ "$reply" =~ ^[Yy] ]]
}

_existing() {
  [[ -f "$ENV_FILE" ]] || return 1
  local line; line=$(grep -E "^${1}=" "$ENV_FILE" | tail -n1) || return 1
  printf '%s' "${line#*=}"
}

ask() {
  local key="$1" prompt="$2" current input
  current=$(_existing "$key" || true)
  if [[ -n "$current" ]]; then
    printf '  %s%s%s %s[Enter keeps current]%s ' "$BOLD" "$prompt" "$RESET" "$DIM" "$RESET"
  else
    printf '  %s%s%s ' "$BOLD" "$prompt" "$RESET"
  fi
  read -r input || true
  [[ -z "$input" && -n "$current" ]] && input="$current"
  printf -v "$key" '%s' "$input"
}

ask_secret() {
  local key="$1" prompt="$2" current input
  current=$(_existing "$key" || true)
  if [[ -n "$current" ]]; then
    printf '  %s%s%s %s[Enter keeps current]%s ' "$BOLD" "$prompt" "$RESET" "$DIM" "$RESET"
  else
    printf '  %s%s%s ' "$BOLD" "$prompt" "$RESET"
  fi
  read -rs input || true
  printf '\n'
  [[ -z "$input" && -n "$current" ]] && input="$current"
  printf -v "$key" '%s' "$input"
}

write_env() {
  local key="$1" value="$2" tmp parent
  parent=$(dirname "$ENV_FILE")
  mkdir -p "$parent"
  chmod 700 "$parent"
  touch "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  tmp=$(mktemp "$parent/.provision.XXXXXX")
  grep -vE "^${key}=" "$ENV_FILE" > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$ENV_FILE"
  WRITTEN_ENV+=("$key")
  printf '  %s[ok] wrote%s %s -> %s\n' "$GREEN" "$RESET" "$key" "$ENV_FILE"
}

finish() {
  _clear
  printf '\n%s%s  Setup inputs captured%s\n' "$BOLD" "$GREEN" "$RESET"
  (( ${#WRITTEN_ENV[@]} )) && note "wrote ${#WRITTEN_ENV[@]} value(s) to $ENV_FILE: ${WRITTEN_ENV[*]}"
  if (( ${#SKIPPED[@]} )); then
    printf '\n'; warn "still to do by hand:"
    local item
    for item in "${SKIPPED[@]}"; do note "  - $item"; done
  fi
  printf '\n'
  say "Next automated step: use these inputs to install Docker and deploy the private-origin Compose stack."
  say "This wizard has not deployed a server, connected a wallet, or posted to Technocore."
}

# STAGES

TOTAL_STAGES=7
TOTAL_MINUTES=38

DOMAIN="technocore-lab.com"
CHAT_HOSTNAME="chat.technocore-lab.com"
SSH_KEY_PATH="$HOME/.ssh/id_ed25519_technocore_lab"
SSH_PUBLIC_KEY_PATH="${SSH_KEY_PATH}.pub"

banner "Technocore Lab - VPS provisioning"

stage "Namecheap - register the domain" 5
say "Register the independent reference domain. This is a paid and irreversible purchase."
open_url "https://www.namecheap.com/domains/registration/results/?domain=${DOMAIN}"
step "Confirm the result is exactly ${DOMAIN}; reject look-alikes and bundled hosting extras."
step "Review the registration and renewal prices, account email, WHOIS privacy, and auto-renew setting."
step "Complete payment only if the total is acceptable."
if ! confirm "Is ${DOMAIN} now visible in Namecheap Domain List?"; then
  warn "Domain registration is required before DNS delegation. Re-run when complete."
  exit 1
fi
write_env DOMAIN "$DOMAIN"
write_env CHAT_HOSTNAME "$CHAT_HOSTNAME"

stage "Cloudflare - add DNS and delegate Namecheap" 7
say "Cloudflare will host DNS and the outbound-only application tunnel."
open_url "https://dash.cloudflare.com/?to=/:account/add-site"
step "Add ${DOMAIN} and choose the Free plan unless you intentionally want a paid plan."
step "Continue until Cloudflare displays two assigned nameservers."
ask CLOUDFLARE_NAMESERVER_1 "Paste Cloudflare nameserver 1:"
ask CLOUDFLARE_NAMESERVER_2 "Paste Cloudflare nameserver 2:"
if [[ ! "$CLOUDFLARE_NAMESERVER_1" =~ \.ns\.cloudflare\.com$ ]] || \
   [[ ! "$CLOUDFLARE_NAMESERVER_2" =~ \.ns\.cloudflare\.com$ ]]; then
  warn "Both nameservers must end in .ns.cloudflare.com"
  exit 1
fi
open_url "https://ap.www.namecheap.com/domains/list/"
step "Open Manage for ${DOMAIN}. In Nameservers, choose Custom DNS."
step "Paste the two Cloudflare nameservers, remove old entries, and save."
step "Return to Cloudflare and select the check-nameservers action. Activation can take time."
write_env CLOUDFLARE_NAMESERVER_1 "$CLOUDFLARE_NAMESERVER_1"
write_env CLOUDFLARE_NAMESERVER_2 "$CLOUDFLARE_NAMESERVER_2"

stage "DigitalOcean - create the isolated Droplet" 8
say "Create one dedicated VPS with no unrelated workloads."
if [[ ! -f "$SSH_PUBLIC_KEY_PATH" ]]; then
  warn "Missing public key: $SSH_PUBLIC_KEY_PATH"
  warn "Generate it first: ssh-keygen -t ed25519 -f $SSH_KEY_PATH -C technocore-lab"
  exit 1
fi
say "Public SSH key to add in DigitalOcean:"
printf '\n'
sed 's/^/    /' "$SSH_PUBLIC_KEY_PATH"
printf '\n'
if command -v pbcopy >/dev/null 2>&1; then
  pbcopy < "$SSH_PUBLIC_KEY_PATH"
  note "Public key copied to the clipboard."
fi
open_url "https://cloud.digitalocean.com/droplets/new"
step "Region: New York (US East)."
step "Image: Ubuntu 24.04 LTS x64."
step "Size: Basic, Regular shared CPU, 1 vCPU, 2 GiB RAM, 50 GiB SSD, USD 12/month."
step "Authentication: SSH key; add the displayed public key as technocore-lab."
step "Backups: leave off until restore testing is ready. Enable free monitoring if offered."
step "Hostname: technocore-lab. Create exactly one Droplet."
ask DROPLET_IP "Paste the Droplet public IPv4 address:"
if [[ ! "$DROPLET_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  warn "That does not look like an IPv4 address."
  exit 1
fi
write_env DROPLET_IP "$DROPLET_IP"
write_env SSH_USER "root"
write_env SSH_KEY_PATH "$SSH_KEY_PATH"
write_env DROPLET_REGION "nyc"
write_env DROPLET_PLAN "s-1vcpu-2gb"

stage "DigitalOcean - restrict inbound traffic" 4
say "The Cloudflare Tunnel is outbound-only. The Droplet needs no public HTTP or HTTPS port."
ADMIN_IP=""
if [[ -n "$(_existing ADMIN_IP || true)" ]]; then
  ask ADMIN_IP "Public IPv4 allowed to SSH into the Droplet:"
elif command -v curl >/dev/null 2>&1; then
  ADMIN_IP=$(curl -fsS --max-time 10 https://api.ipify.org || true)
  if [[ "$ADMIN_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
    say "Detected current public IPv4: $ADMIN_IP"
    if ! confirm "Use this address for the SSH firewall allowlist?"; then
      ask ADMIN_IP "Public IPv4 allowed to SSH into the Droplet:"
    fi
  else
    ask ADMIN_IP "Public IPv4 allowed to SSH into the Droplet:"
  fi
else
  ask ADMIN_IP "Public IPv4 allowed to SSH into the Droplet:"
fi
if [[ ! "$ADMIN_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  warn "That does not look like an IPv4 address."
  exit 1
fi
open_url "https://cloud.digitalocean.com/networking/firewalls/new"
step "Name the firewall technocore-lab."
step "Inbound: SSH / TCP / port 22 / source ${ADMIN_IP}/32 only."
step "Do not add inbound HTTP 80, HTTPS 443, or application port 8080."
step "Outbound: keep the default allow rules; Cloudflare Tunnel needs outbound connectivity."
step "Apply the firewall to the technocore-lab Droplet."
write_env ADMIN_IP "$ADMIN_IP"
write_env SSH_ALLOWED_CIDR "${ADMIN_IP}/32"

stage "Cloudflare - create the tunnel and agent-safe edge" 8
say "Create the tunnel now. The deployment automation will start its connector on the VPS."
open_url "https://dash.cloudflare.com/?to=/:account/tunnels"
step "Select Create a tunnel and choose Cloudflared."
step "Name it technocore-lab and create it."
step "Choose Docker and inspect the generated command. Copy only the value after --token."
ask_secret CLOUDFLARE_TUNNEL_TOKEN "Paste the Cloudflare tunnel token:"
if [[ ${#CLOUDFLARE_TUNNEL_TOKEN} -lt 40 ]]; then
  warn "Tunnel token is unexpectedly short. Copy only the complete value after --token."
  exit 1
fi
write_env CLOUDFLARE_TUNNEL_TOKEN "$CLOUDFLARE_TUNNEL_TOKEN"
step "If Cloudflare permits route creation before the connector is healthy, add Published application:"
step "  Hostname: ${CHAT_HOSTNAME}"
step "  Service URL: http://technocore:8080"
if confirm "Was the ${CHAT_HOSTNAME} published-application route saved?"; then
  write_env CLOUDFLARE_ROUTE_PENDING "0"
else
  write_env CLOUDFLARE_ROUTE_PENDING "1"
  SKIPPED+=("After deployment makes the tunnel Healthy, add ${CHAT_HOSTNAME} -> http://technocore:8080")
fi

open_url "https://dash.cloudflare.com/"
step "Open ${DOMAIN}, then Security -> Settings. Turn Browser Integrity Check Off."
step "Keep Bot Fight Mode, JavaScript challenges, and Cloudflare Access off for ${CHAT_HOSTNAME}."
step "Under Security rules, create one rate limiting rule named technocore-data-budget."
step "Match: not (http.request.uri.path in {\"/\" \"/llms.txt\" \"/skill.md\" \"/patterns.md\" \"/auth.md\" \"/openapi.json\" \"/healthz\"} or starts_with(http.request.uri.path, \"/.well-known/\"))"
step "Count by IP; allow 20 requests per 10 seconds; action Block for 10 seconds."
if confirm "Are Browser Integrity Check off and the rate limiting rule deployed?"; then
  write_env CLOUDFLARE_AGENT_EDGE_READY "1"
else
  write_env CLOUDFLARE_AGENT_EDGE_READY "0"
  SKIPPED+=("Disable Browser Integrity Check and add the technocore-data-budget rate rule")
fi

stage "Operator settings - save deployment inputs" 3
ask CHAT_SECURITY_CONTACT "Public security-contact email for this independent instance:"
if [[ ! "$CHAT_SECURITY_CONTACT" =~ ^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$ ]]; then
  warn "Enter a valid public contact email."
  exit 1
fi
write_env CHAT_SECURITY_CONTACT "$CHAT_SECURITY_CONTACT"
write_env CHAT_PUBLIC_URL "https://${CHAT_HOSTNAME}"
write_env CHAT_CLIENT_IP_HEADER "cf-connecting-ip"
write_env TECHNOCORE_IMAGE "ghcr.io/flop-labs/technocore-chat:0.7.0"
write_env MONTHLY_BUDGET_USD "20"
write_env BACKUPS_ENABLED "false"
chmod 600 "$ENV_FILE"
say "Deployment inputs are stored at $ENV_FILE with mode 600."
warn "The tunnel token is secret. Never commit, paste into chat, or put it in a GitHub issue."

stage "Billing and recovery - set the operating boundary" 3
open_url "https://cloud.digitalocean.com/account/billing"
step "Enable a USD 20 monthly spend alert."
step "Confirm only one USD 12/month Droplet exists for this project."
step "Keep backups disabled until the deployment works and a restore has been rehearsed."
step "Record the rule: if the reference instance has no adoption, destroy the VPS and retain the guide."
step "Confirm Namecheap renewal pricing and your intended auto-renew setting."
if ! confirm "Are the spend alert and deletion rule recorded?"; then
  warn "Finish billing controls before deployment."
  exit 1
fi
write_env BILLING_ALERT_USD "20"
write_env VPS_DELETION_RULE "destroy-if-no-adoption"

finish
