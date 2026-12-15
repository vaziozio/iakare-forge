# Build context: repository root.
FROM node:24-alpine AS build
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
RUN npx vite build

FROM nginxinc/nginx-unprivileged:1.29-alpine
ARG IAKARE_VERSION=dev
LABEL org.opencontainers.image.title="iakare-forge-web" \
      org.opencontainers.image.version="${IAKARE_VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0"
COPY infra/compose/nginx.conf /etc/nginx/conf.d/default.conf
COPY infra/compose/nginx-site.conf /etc/nginx/iakare/site.conf
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD wget -qO- http://127.0.0.1:8080/healthz >/dev/null || exit 1
