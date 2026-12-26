# Build context: the repository root.

FROM node:24.24-bookworm-slim AS dependencies

WORKDIR /repo/apps/web
RUN chown -R node:node /repo
USER node

COPY --chown=node:node apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund


FROM dependencies AS development

ENV NG_CLI_ANALYTICS=false

COPY --chown=node:node apps/web/ ./
# The API client types are generated from, and checked against, this contract.
COPY --chown=node:node services/backend/openapi/ /repo/services/backend/openapi/

EXPOSE 8080
CMD ["npx", "ng", "serve"]


FROM dependencies AS build

ENV NG_CLI_ANALYTICS=false

COPY --chown=node:node apps/web/ ./
RUN npx ng build


FROM nginxinc/nginx-unprivileged:1.30-alpine AS production

COPY apps/web/nginx/default.conf /etc/nginx/conf.d/default.conf
COPY apps/web/nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=build /repo/apps/web/dist/web/browser/ /usr/share/nginx/html/

EXPOSE 8080
