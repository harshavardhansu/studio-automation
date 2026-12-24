# The web pages, and the gateway in front of everything (Caddy: TLS, addresses, security headers).
# Build in the repository's main folder: docker build -f frontend/Dockerfile -t studio-automation/gateway:<version> .
FROM node:24-alpine AS build
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts
COPY frontend ./
RUN npm run build

# The newest release of Caddy (2.11.9, November 2026) brings libraries along for which there are corrections since.
# With a newer release, look whether this is still needed: the security scan on GitHub says so.
FROM golang:1.27.5-alpine3.24 AS gateway
RUN apk add --no-cache git
RUN go install github.com/caddyserver/xcaddy/cmd/xcaddy@v0.4.7
RUN CGO_ENABLED=0 xcaddy build v2.11.9 --output /caddy \
      --replace golang.org/x/net=golang.org/x/net@v0.65.0 \
      --replace github.com/klauspost/compress=github.com/klauspost/compress@v1.21.0

FROM alpine:3.25.1
RUN apk upgrade --no-cache \
 && apk add --no-cache ca-certificates mailcap \
 && mkdir -p /config/caddy /data/caddy && chown -R 10002:10002 /config /data
COPY --from=gateway /caddy /usr/bin/caddy
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /src/frontend/dist /srv
ENV XDG_CONFIG_HOME=/config XDG_DATA_HOME=/data
# Docker lets every user open the ports 80 and 443 inside a container (since version 20.10).
USER 10002:10002
EXPOSE 80 443
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
