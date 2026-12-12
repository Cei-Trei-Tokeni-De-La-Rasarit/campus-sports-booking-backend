# Imaginea variantei publicate online (KAN-150): frontend-ul construit și
# API-ul, servite de același server, în spatele paginii cu parola de acces.

# 1. Frontend-ul, construit din repository-ul lui (ramura main).
FROM node:22-alpine AS frontend
ARG FRONTEND_REPO=https://github.com/Cei-Trei-Tokeni-De-La-Rasarit/campus-sports-booking-frontend.git
ARG FRONTEND_REF=main
RUN apk add --no-cache git
# Se schimbă la fiecare commit nou pe main, deci pasul următor nu e luat
# din cache-ul unei construiri vechi.
ADD https://api.github.com/repos/Cei-Trei-Tokeni-De-La-Rasarit/campus-sports-booking-frontend/git/refs/heads/${FRONTEND_REF} /tmp/frontend-version.json
WORKDIR /frontend
RUN git clone --depth 1 --branch "$FRONTEND_REF" "$FRONTEND_REPO" .
RUN npm ci
# API-ul e pe același site, la /api.
RUN VITE_API_URL=/api npm run build

# 2. Backend-ul, care servește și frontend-ul construit.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY --from=frontend /frontend/dist ./frontend-dist
# Serverul nu rulează ca root.
RUN useradd --create-home --uid 10001 aplicatie
USER aplicatie
EXPOSE 10000
# Adresa vizitatorului (pentru limita de încercări) o citește poarta din
# X-Forwarded-For, cu TRUST_PROXY=true (render.yaml).
CMD ["sh", "-c", "uvicorn app.online:create_site_from_environment --factory --host 0.0.0.0 --port ${PORT:-10000}"]
