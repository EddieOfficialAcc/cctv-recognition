---
description: 'Project rules for the CCTV Recognition (RetailVision) internal app — FastAPI backend, React/TypeScript frontend, SQL Server, deployed with Docker Compose on the fixed PRD server. Load for any code generation, review, debugging or deployment task in this repository.'
applyTo: '**'
---

# CCTV Recognition (RetailVision)

Internal Best Mart 360 retail CCTV **health and visual anomaly inspection** system:
scheduled Dahua/Hikvision snapshot capture → LLM vision review → human review of
findings, plus a weekly comparison board, storage management and support tickets.
Not a public product. Every user is a staff account.

**`README.md` is the product specification** (1,100+ lines). Read the relevant
section before changing behavior, and update it in the same commit when behavior
changes.

## Environments

PRD is the only environment. There is no staging, so changes are made and verified
directly against PRD. Do not ask for a staging plan or a risk sign-off.

| Item | Value |
| --- | --- |
| Host | `192.168.101.250` (Ubuntu, hostname `ubuntu102`) |
| SSH | `ssh adminctd@192.168.101.250` |
| App URL | `https://192.168.101.250/` (HTTP :80 redirects to HTTPS) |
| API base | `https://192.168.101.250/api` |
| Compose project | `cctv-recognition` |
| Repo checkout on server | `~/cctv-recognition` |
| Compose files | `compose.yaml` + `compose.server.yaml` (Linux only) |
| Backend env file | `/opt/cctv-recognition/backend.env` (mode 600, outside Git) |
| TLS material | `deploy/tls/fullchain.pem`, `deploy/tls/privkey.pem` (Git-ignored) |
| Snapshot archive | `./camera-snapshots` → `/snapshots` in containers |

Containers (from `docker ps` on PRD):

| Container | Image / command | Ports |
| --- | --- | --- |
| `cctv-recognition-frontend-1` | nginx, `/docker-entrypoint.sh` | `80→8080`, `443→8443` |
| `cctv-recognition-backend-1` | uvicorn, `app.main:app` (healthy) | `8000` internal only |
| `sqlserver-db` | `mcr.microsoft.com/mssql/server:2022-latest` | `1433` |

`sqlserver-db` is **pre-existing and not managed by this Compose project**: never
stop, recreate, prune or `down -v` it, and never touch its volumes.

## Stack

- **Backend** — Python 3.12, FastAPI, uvicorn, `pyodbc`, `pydantic-settings`,
  Pillow, OpenCV headless, `holidays`, `croniter`. No ORM, no SQLite at runtime.
- **Frontend** — React 19, TypeScript (strict, `tsc -b`), Vite 8, Tailwind CSS 4,
  oxlint. No router library, no state library, no UI kit.
- **Database** — SQL Server 2022, schema `dbo`, parameterized SQL only.
- **Delivery** — Docker Compose; CI (`.github/workflows/ci.yml`) only tests and
  builds images, it never deploys. Deployment is manual over SSH.

## Deployment to PRD
ssh adminctd@192.168.101.250
cd ~/cctv-recognition
git pull
export BACKEND_ENV_FILE=/opt/cctv-recognition/backend.env
docker compose -p cctv-recognition -f compose.yaml -f compose.server.yaml \
  up -d --build --wait
docker compose -p cctv-recognition -f compose.yaml -f compose.server.yaml ps
curl -fsSk https://192.168.101.250/api/health/database

## Performance
You should pay attention to the performance issue. Especially, when it comes to
database queries and image processing, as these are the most resource-intensive
operations in the system. Pay attention the conconurrency issue as well.