FROM node:24-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f AS dependencies
WORKDIR /app
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci

FROM dependencies AS builder
COPY apps/web/ ./
RUN npm run lint && npm run build
# NFR-094: dist/version.json names the build (same shape as /health/version), served by nginx as
# /version.json. Values without the expected format are written as "unknown"; local builds say "unknown".
ARG GIT_SHA=unknown
ARG BUILD_RUN_ID=unknown
ARG BUILD_TIME=unknown
ARG IMAGE_REF=unknown
RUN set -eu; \
    v() { if printf '%s' "$1" | grep -Eqx "$2"; then printf '%s' "$1"; else printf unknown; fi; }; \
    printf '{"service":"web","revision":"%s","runId":"%s","builtAt":"%s","image":"%s"}\n' \
      "$(v "$GIT_SHA" '[0-9a-f]{7,40}')" \
      "$(v "$BUILD_RUN_ID" '[0-9]{1,20}')" \
      "$(v "$BUILD_TIME" '[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z')" \
      "$(v "$IMAGE_REF" '[a-z0-9][a-z0-9._:-]*(/[a-z0-9][a-z0-9._:-]*)*(@sha256:[0-9a-f]{64})?')" \
      > dist/version.json

# Test-only image: actual Chromium (and WebKit for the NFR-060 mobile matrix) against the separately served applications.
FROM dependencies AS browser
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN npx playwright install --with-deps chromium webkit
COPY apps/web/playwright.config.ts ./
COPY apps/web/tests/ ./tests/
USER node
CMD ["npm", "run", "test:browser"]

FROM nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e AS runner
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 NGINX_ENVSUBST_FILTER="^NGINX_LOCAL_RESOLVERS$"
COPY apps/web/nginx.conf /etc/nginx/templates/default.conf.template
# NFR-052: the TLS listener, enabled at start only when the certificate secrets are mounted (40-web-tls.sh).
COPY apps/web/nginx-tls.conf /etc/nginx/web-tls.conf.template
COPY --chmod=0755 apps/web/docker-entrypoint.d/40-web-tls.sh /docker-entrypoint.d/40-web-tls.sh
COPY --from=builder /app/dist/ /usr/share/nginx/html/
# NFR-094: the image label carries the same revision as /version.json.
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.revision=$GIT_SHA
USER 101
EXPOSE 8080 8443
HEALTHCHECK --interval=5s --timeout=3s CMD wget -q -O /dev/null http://127.0.0.1:8080/health/live || exit 1
