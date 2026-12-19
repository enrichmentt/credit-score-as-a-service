# ---------- Stage 1: сборка статики ----------
FROM node:20-alpine AS assets
WORKDIR /build
# Если фронтенд вырастет до SPA — здесь будет npm ci && npm run build.
# Сейчас статика готова как есть, просто валидируем наличие файлов.
COPY frontend/index.html ./
RUN test -s index.html

# ---------- Stage 2: runtime — nginx ----------
FROM nginx:1.27-alpine AS runtime

# Непривилегированный порт 8080 вместо 80
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=assets /build/index.html /usr/share/nginx/html/index.html

RUN chown -R nginx:nginx /usr/share/nginx/html /var/cache/nginx \
    && touch /var/run/nginx.pid && chown nginx:nginx /var/run/nginx.pid

USER nginx
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s \
  CMD wget -qO- http://127.0.0.1:8080/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]
