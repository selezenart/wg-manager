# Deploying WG Manager on a small server

One VPS runs everything with Docker Compose: Caddy (HTTPS), the Django app
(gunicorn), a Celery worker and beat, PostgreSQL and Redis. A 2 vCPU / 4 GB
server (e.g. Hetzner CX22, about 4–5 € a month, in Germany) is plenty for a few WGs.

## 1. Server

1. Create an Ubuntu 24.04 server and add your SSH key.
2. Point a DNS **A record** (and AAAA, if the server has IPv6) for your domain,
   e.g. `wg.example.de`, at the server's IP.
3. Log in and prepare it:

```bash
ssh root@<server-ip>
apt update && apt upgrade -y
adduser --disabled-password deploy && usermod -aG sudo deploy
mkdir -p /home/deploy/.ssh && cp ~/.ssh/authorized_keys /home/deploy/.ssh/ && chown -R deploy: /home/deploy/.ssh
curl -fsSL https://get.docker.com | sh && usermod -aG docker deploy
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443 && ufw --force enable
```

Then turn off password and root SSH logins (`PasswordAuthentication no`,
`PermitRootLogin no` in `/etc/ssh/sshd_config`, then `systemctl reload ssh`)
and continue as `deploy`.

## 2. App

```bash
ssh deploy@<server-ip>
git clone https://github.com/selezenart/wg-manager.git && cd wg-manager
cp .env.prod.example .env && nano .env      # fill in every value
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser
```

Caddy fetches the certificate on first start; after a minute the app is at
`https://<your domain>`. Check it:

```bash
curl -fsS https://<your domain>/healthz          # prints: ok
docker compose -f docker-compose.prod.yml exec web python manage.py check --deploy --fail-level WARNING
```

## 3. Updates

```bash
./deploy/deploy.sh
```

It pulls `main`, rebuilds, restarts (migrations run on start), waits until the
app is healthy and runs Django's deployment checklist.

## 4. Backups

```bash
crontab -e
# add:
15 3 * * * /home/deploy/wg-manager/deploy/backup.sh >> /home/deploy/backup.log 2>&1
```

Every night: a compressed database dump and an archive of the receipts in
`backups/`, kept for 14 days. Copy that folder somewhere else now and then,
e.g. `rsync -a deploy@<server-ip>:wg-manager/backups/ ~/wg-backups/`.
Restoring is described at the top of `deploy/backup.sh`.

## 5. E-mail

Reminders need an SMTP account. Put it in `.env` as one URL, e.g.
`EMAIL_URL=smtp+tls://user:password@smtp.example.de:587`, and set
`DEFAULT_FROM_EMAIL` to an address that provider allows you to send from.
Without `EMAIL_URL` the mails are only written to the worker log.

## Trying the production setup on a laptop

Use `DOMAIN=localhost` (with `ALLOWED_HOSTS=localhost`,
`CSRF_TRUSTED_ORIGINS=https://localhost`, `SITE_URL=https://localhost`) in a
separate env file. Caddy then serves HTTPS with its own local certificate:

```bash
ENV_FILE=.env.prodtest docker compose -p wg-prodtest --env-file .env.prodtest \
  -f docker-compose.prod.yml up -d --build
curl -k https://localhost/healthz
```
