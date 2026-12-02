#!/usr/bin/env bash
# Installation du serveur pour TFT Tracker (Ubuntu 22.04 / 24.04), une seule fois :
#   sudo bash setup-server.sh
# Prévu pour AWS EC2 et Oracle Cloud (images Ubuntu) ; marche aussi sur un VPS Ubuntu classique.
# Le script peut être relancé sans risque : il ne refait que ce qui manque.
set -euo pipefail

APP_DIR=/opt/tft-tracker
DEPLOY_USER=deploy
KEY=/root/tft-deploy-key

[ "$(id -u)" -eq 0 ] || { echo "Lance ce script avec sudo : sudo bash $0"; exit 1; }

echo "==> Mise à jour du système"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq rsync curl ufw >/dev/null

echo "==> Docker"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker >/dev/null

echo "==> Swap de 1 Go (évite les plantages mémoire sur les petits serveurs)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 1G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "==> Utilisateur $DEPLOY_USER"
id "$DEPLOY_USER" >/dev/null 2>&1 || adduser --disabled-password --gecos "" "$DEPLOY_USER" >/dev/null
usermod -aG docker "$DEPLOY_USER"
install -d -m 755 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_DIR" "$APP_DIR/data"

echo "==> Clé SSH de déploiement (pour GitHub Actions)"
install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "/home/$DEPLOY_USER/.ssh"
[ -f "$KEY" ] || ssh-keygen -q -t ed25519 -N "" -C "github-actions-tft-tracker" -f "$KEY"
AUTH="/home/$DEPLOY_USER/.ssh/authorized_keys"
touch "$AUTH"
grep -qF "$(cat "$KEY.pub")" "$AUTH" || cat "$KEY.pub" >> "$AUTH"
chown "$DEPLOY_USER:$DEPLOY_USER" "$AUTH"
chmod 600 "$AUTH"

echo "==> Fichier .env (à remplir)"
if [ ! -f "$APP_DIR/.env" ]; then
  cat > "$APP_DIR/.env" <<'EOF'
DISCORD_TOKEN=
RIOT_API_KEY=
DEFAULT_REGION=EUW
DEV_GUILD_ID=
POLL_SECONDS=60
HISTORY_EVERY=3
CDRAGON_LANG=fr_fr
EOF
fi
chown "$DEPLOY_USER:$DEPLOY_USER" "$APP_DIR/.env"
chmod 600 "$APP_DIR/.env"

echo "==> Pare-feu"
if [ -f /etc/iptables/rules.v4 ]; then
  # Images Oracle Cloud : un pare-feu iptables est déjà en place (SSH seul autorisé en entrée).
  # On n'active pas ufw par-dessus, qui entre en conflit avec ces règles.
  echo "    pare-feu iptables d'Oracle déjà actif, rien à changer"
else
  ufw allow OpenSSH >/dev/null
  ufw --force enable >/dev/null
fi

# IP publique : métadonnées DigitalOcean, sinon service externe (EC2 et Oracle ne l'exposent pas simplement)
IP=$(curl -fsS -m 3 http://169.254.169.254/metadata/v1/interfaces/public/0/ipv4/address 2>/dev/null \
     || curl -fsS -m 5 https://api.ipify.org 2>/dev/null \
     || curl -fsS -m 5 https://ifconfig.me 2>/dev/null \
     || hostname -I | awk '{print $1}')

cat <<EOF

=====================================================================
 Serveur prêt. Ajoute ces 3 secrets dans GitHub :
 dépôt > Settings > Secrets and variables > Actions > New repository secret
=====================================================================

--- Secret DEPLOY_HOST ---------------------------------------------
$IP

--- Secret DEPLOY_KNOWN_HOSTS (toutes les lignes) ------------------
$(for f in /etc/ssh/ssh_host_*_key.pub; do echo "$IP $(cut -d' ' -f1,2 "$f")"; done)

--- Secret DEPLOY_SSH_KEY (de BEGIN à END inclus) ------------------
$(cat "$KEY")
---------------------------------------------------------------------

Ensuite :
  1. Remplis le .env du serveur :   sudo nano $APP_DIR/.env
  2. Une fois la clé copiée dans GitHub, supprime-la du serveur :
       sudo shred -u $KEY
  3. Sur GitHub : onglet Actions > CI/CD > Run workflow (ou fais un push sur main).
EOF
