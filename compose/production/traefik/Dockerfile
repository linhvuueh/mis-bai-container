FROM docker.io/traefik:v3.7.23
# Vá bảo mật gói Alpine có sẵn bản sửa (trivy, story 10.3; docs/security/10-3-quet-bao-mat.md).
RUN apk upgrade --no-cache
# Không ACME (TLS kết thúc ở Cloudflare, story 10.1): chỉ chép cấu hình.
COPY ./compose/production/traefik/traefik.yml /etc/traefik/traefik.yml
