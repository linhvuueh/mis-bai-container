# SPA tĩnh cho stack production (story 10.1, AD-22): build bằng Node trong container (không
# chạy npm trên máy host), phục vụ bằng nginx có history fallback về index.html.
FROM docker.io/node:26-bookworm-slim AS build

WORKDIR /app

COPY ./frontend/package.json ./frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci

COPY ./frontend/ ./
# Checkout trên Windows có thể mang CRLF: chuẩn hóa index.html về LF để hash CSP của script
# inline (compose/production/traefik/traefik.yml) khớp đúng nội dung được phục vụ.
RUN sed -i 's/\r$//' index.html \
  && npm run build

FROM docker.io/nginx:1.31.8-alpine
# Vá bảo mật gói Alpine có sẵn bản sửa (trivy, story 10.3; docs/security/10-3-quet-bao-mat.md).
RUN apk upgrade --no-cache
COPY ./compose/production/spa/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
