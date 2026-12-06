#!/bin/bash
# Paste this whole script into Oracle's "Cloud-init script" box when creating the VM.
# It installs everything and starts the site by itself, so no SSH or PC is needed.

# >>> EDIT THIS LINE: your public GitHub repo that holds the project files <<<
REPO="https://github.com/YOUR_GITHUB_USERNAME/manga-script-web.git"

# Optional: your own domain (e.g. yourname.duckdns.org). Leave empty to get a free
# address like 129-146-10-20.sslip.io based on the VM's public IP.
DOMAIN=""

set -x
export DEBIAN_FRONTEND=noninteractive

# Open web ports in the VM's firewall (Oracle's Ubuntu image blocks them)
iptables -I INPUT 6 -p tcp --dport 80 -j ACCEPT
iptables -I INPUT 6 -p tcp --dport 443 -j ACCEPT
apt-get update
apt-get install -y git curl iptables-persistent
netfilter-persistent save

# Docker
curl -fsSL https://get.docker.com | sh

# App
git clone "$REPO" /opt/app
cd /opt/app

if [ -z "$DOMAIN" ]; then
  IP=$(curl -s https://ifconfig.me || curl -s https://api.ipify.org)
  DOMAIN="${IP//./-}.sslip.io"
fi
echo "DOMAIN=$DOMAIN" > .env

docker compose up -d --build
echo "READY: https://$DOMAIN" > /root/site-address.txt
