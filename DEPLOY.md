# Production'ga chiqarish (server)

Kompyuterdagi ngrok o'rniga doimiy server: 24/7 ishlaydi, o'z domeni va HTTPS bilan.

## Kerak bo'ladi
- VPS: 2 vCPU / 4 GB RAM, Ubuntu 22.04+ (Hetzner, DigitalOcean, AWS Lightsail — oyiga ~$10–20).
- Domen, masalan `app.shirokov.ai` → A-yozuv server IP'siga.
- Serverga Docker o'rnatilgan bo'lsin (`curl -fsSL https://get.docker.com | sh`).

## 1. Kodni serverga olish (GitHub, faqat o'qish huquqi)
```bash
ssh-keygen -t ed25519 -f ~/.ssh/ai_sales_deploy -N ""          # serverda
gh repo deploy-key add ~/.ssh/ai_sales_deploy.pub -R miraziz-Developer/ai-sales-employee  # lokal
GIT_SSH_COMMAND="ssh -i ~/.ssh/ai_sales_deploy" git clone git@github.com:miraziz-Developer/ai-sales-employee.git /opt/ai-sales
```

## 2. Serverda `.env`
`.env.example` dan nusxa oling va to'ldiring. Muhim:
```
DOMAIN=app.shirokov.ai
POSTGRES_PASSWORD=<openssl rand -hex 24>
PUBLIC_BASE_URL=https://app.shirokov.ai
VAPI_API_KEY=...            VAPI_PUBLIC_KEY=...
VAPI_WEBHOOK_SECRET=<openssl rand -hex 32>
TELEGRAM_BOT_TOKEN=...      ADMIN_API_KEY=<openssl rand -hex 24>
```

## 3. Ishga tushirish — ikki rejim

**A. Alohida server** (80/443 bo'sh, domen bor):
```bash
docker compose --profile app --profile https up -d --build --wait
```
Postgres → migratsiyalar → API → worker → dialer → har kungi backup → Caddy (Let's Encrypt HTTPS).

**B. Umumiy server** (80/443 boshqa loyiha band qilgan — masalan nginx):
```bash
COMPOSE_PROJECT_NAME=ai-sales API_PORT=8100 PG_PORT=5444 \
  docker compose --profile app --profile tunnel up -d --build --wait
docker compose -p ai-sales logs tunnel | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' | tail -1
```
Hech qanday port ochilmaydi va boshqa konteynerlarga tegilmaydi; Cloudflare Tunnel bepul https manzil
beradi. Manzil tunnel qayta ishga tushganda o'zgaradi — 4-qadamni qayta bajaring.
Doimiy yechim: domen + mavjud nginx'da `proxy_pass http://127.0.0.1:8100;` yoki Cloudflare named tunnel.

**C. Umumiy server + doimiy bepul manzil (Tailscale Funnel)** — hozirgi demo shu rejimda:
```bash
# .env: TS_AUTHKEY=tskey-auth-...  TS_HOSTNAME=natasha  PUBLIC_BASE_URL=https://natasha.<tailnet>.ts.net
docker compose --profile app --profile funnel up -d --build --wait
docker compose exec api python scripts/sync_vapi_webhook.py
```
Manzil o'zgarmaydi (`https://natasha.bee-paridae.ts.net`), sertifikat Let's Encrypt, host portlari
ishlatilmaydi. Tailscale admin panelida HTTPS yoqilgan bo'lishi kerak.

## 4. Vapi'ni serverga yo'naltirish
`.env` da `PUBLIC_BASE_URL=https://...` ni yangilang, keyin:
```bash
docker compose -p ai-sales up -d api   # yangi .env ni o'qishi uchun
docker compose -p ai-sales exec api python scripts/sync_vapi_webhook.py
```

## 5. Agentlik qo'shish
README → "Onboard a new agency". Admin API: `https://DOMAIN/docs`.

## Ishlatish
| Vazifa | Buyruq |
|---|---|
| Holat | `docker compose --profile app ps` |
| Loglar (JSON) | `docker compose --profile app logs -f api worker dialer` |
| Yangilash | kodni ko'chiring → `docker compose --profile app up -d --build --wait` |
| Backup'lar | `./backups/sales_ai-*.dump` (14 kun saqlanadi) — serverdan tashqariga ham nusxalang |
| Tiklash | `docker compose exec -T postgres pg_restore -U app -d sales_ai --clean < backups/FILE.dump` |

## Xavfsizlik ro'yxati
- Barcha kalitlarni yangilang (chatda ochiq qolganlarini albatta): Vapi, Telegram, admin.
- Serverda faqat 22, 80, 443 portlar ochiq bo'lsin (`ufw allow 22,80,443/tcp`).
- Postgres va API faqat `127.0.0.1` da — tashqaridan faqat Caddy orqali.
