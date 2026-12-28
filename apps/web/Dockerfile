FROM node:22-alpine AS builder

RUN corepack enable

WORKDIR /workspace

COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY patches/rinova-privacy.patch ./patches/
COPY packages/ui/package.json ./packages/ui/
COPY apps/web/package.json ./apps/web/
COPY e2e/package.json ./e2e/

RUN pnpm install --filter @agent-studio/web... --frozen-lockfile

COPY packages/ui ./packages/ui
COPY apps/web ./apps/web

RUN pnpm --filter @agent-studio/web build

FROM nginx:1.27-alpine

COPY apps/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /workspace/apps/web/dist /usr/share/nginx/html

EXPOSE 80
