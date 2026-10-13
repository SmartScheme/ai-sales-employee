# Production'ga chiqarish (server)

Kompyuterdagi ngrok o'rniga doimiy server: 24/7 ishlaydi, o'z domeni va HTTPS bilan.

## Kerak bo'ladi
- VPS: 2 vCPU / 4 GB RAM, Ubuntu 22.04+ (Hetzner, DigitalOcean, AWS Lightsail — oyiga ~$10–20).
- Domen, masalan `app.shirokov.ai` → A-yozuv server IP'siga.
- Serverga Docker o'rnatilgan bo'lsin (`curl -fsSL https://get.docker.com | sh`).

## 1. Kodni serverga ko'chirish
```bash
rsync -av --exclude .venv --exclude .run --exclude .env ./ user@SERVER:/opt/ai-sales/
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

## 3. Ishga tushirish
```bash
cd /opt/ai-sales
docker compose --profile app up -d --build --wait
```
Bu: Postgres → migratsiyalar → API → worker → dialer → har kungi backup → Caddy (Let's Encrypt HTTPS avtomatik).

## 4. Vapi'ni serverga yo'naltirish
```bash
docker compose --profile app exec api python /app/scripts/sync_vapi_webhook.py
```
(yoki lokal mashinadan `PUBLIC_BASE_URL` ni server domeniga qo'yib `uv run python scripts/sync_vapi_webhook.py`)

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
