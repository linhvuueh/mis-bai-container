FROM docker.io/traefik:v3.7.16
# Không ACME (TLS kết thúc ở Cloudflare, story 10.1): chỉ chép cấu hình.
COPY ./compose/production/traefik/traefik.yml /etc/traefik/traefik.yml
