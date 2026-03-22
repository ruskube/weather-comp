# ATMOS — Weather Dashboard

Multi-location weather comparison dashboard. Displays current temperatures for up to 6 cities in a bar chart and a detailed conditions table (humidity, precipitation, wind speed).

**Data source**: [Open-Meteo](https://open-meteo.com/) — free, no API key required.

---

## Project Structure

```
weather-dashboard/
├── backend/
│   ├── main.py           # FastAPI app + APScheduler polling
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── index.html        # Single-file SPA (Chart.js + vanilla JS)
│   ├── nginx.conf        # Reverse-proxies /api → backend
│   └── Dockerfile
├── helm/
│   └── weather-dashboard/
│       ├── Chart.yaml
│       ├── values.yaml
│       └── templates/
│           ├── _helpers.tpl
│           ├── backend-deployment.yaml
│           ├── frontend-deployment.yaml
│           ├── services.yaml
│           ├── ingress.yaml
│           ├── configmap.yaml
│           ├── extras.yaml       # HPA, PDB, ServiceAccount
│           └── NOTES.txt
└── docker-compose.yml    # Local development
```

---

## Quick Start — Local Dev

```bash
# Build & run both services
docker compose up --build

# Open the dashboard
open http://localhost:8080

# Hit the API directly
curl http://localhost:8000/api/weather | jq
```

---

## Kubernetes Deployment (Helm)

### Prerequisites
- Kubernetes cluster ≥ 1.26
- Helm 3.x
- An ingress controller (nginx recommended)
- Images pushed to your registry

### 1. Build & push images

```bash
# Backend
docker build -t your-registry/weather-backend:1.0.0 ./backend
docker push your-registry/weather-backend:1.0.0

# Frontend
docker build -t your-registry/weather-frontend:1.0.0 ./frontend
docker push your-registry/weather-frontend:1.0.0
```

### 2. Configure values

Edit `helm/weather-dashboard/values.yaml`:
```yaml
image:
  backend:
    repository: your-registry/weather-backend
    tag: "1.0.0"
  frontend:
    repository: your-registry/weather-frontend
    tag: "1.0.0"

ingress:
  hosts:
    - host: weather.yourdomain.com
      paths:
        - path: /
          pathType: Prefix
```

### 3. Install

```bash
# Create namespace
kubectl create namespace weather

# Install chart
helm install atmos ./helm/weather-dashboard \
  --namespace weather \
  --values ./helm/weather-dashboard/values.yaml

# Watch rollout
kubectl rollout status deployment -n weather
```

### 4. Upgrade

```bash
helm upgrade atmos ./helm/weather-dashboard \
  --namespace weather \
  --values ./helm/weather-dashboard/values.yaml
```

### 5. Uninstall

```bash
helm uninstall atmos --namespace weather
```

---

## Configuration Reference

| Value | Default | Description |
|---|---|---|
| `replicaCount.backend` | `2` | Backend pod replicas |
| `replicaCount.frontend` | `2` | Frontend pod replicas |
| `backend.refreshIntervalMinutes` | `15` | How often to poll Open-Meteo |
| `backend.locations` | 6 world cities | Locations to pre-fetch |
| `autoscaling.enabled` | `false` | Enable HPA |
| `podDisruptionBudget.enabled` | `true` | Enable PDB |
| `ingress.enabled` | `true` | Expose via Ingress |

---

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness check |
| `GET` | `/api/weather` | Current cached weather for all locations |
| `POST` | `/api/weather/refresh` | Force immediate cache refresh |
| `POST` | `/api/weather/custom` | Fetch weather for custom lat/lon list |

### Custom locations example

```bash
curl -X POST http://localhost:8000/api/weather/custom \
  -H "Content-Type: application/json" \
  -d '{"locations": [{"name": "Dubai", "lat": 25.2048, "lon": 55.2708}]}'
```

---

## Architecture

```
User Browser
     │  HTTP
     ▼
[nginx frontend]   ─── /api/* proxied ──▶  [FastAPI backend]
  :80 / Ingress                                  :8000
                                                  │
                                           APScheduler
                                           (every 15 min)
                                                  │
                                                  ▼
                                          Open-Meteo API
                                        (free, no key needed)
```

The backend keeps an in-memory cache. On startup it fetches all configured locations immediately, then refreshes on the configured interval. No database or Redis required for the default single-node setup. For HA (multiple backend replicas), consider adding a Redis cache layer so all pods share state.
