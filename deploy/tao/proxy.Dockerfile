# syntax=docker/dockerfile:1
# 入口镜像：构建新前端，交给 nginx 提供静态文件并反向代理到 web。
FROM node:24-alpine AS builder
RUN corepack enable
WORKDIR /workspace
# 先只拷贝清单，依赖没变时复用缓存
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY patches/rinova-privacy.patch ./patches/
COPY packages/ui/package.json ./packages/ui/
COPY apps/studio/package.json ./apps/studio/
RUN pnpm install --filter @tao/studio... --frozen-lockfile
COPY packages/ui ./packages/ui
COPY apps/studio ./apps/studio
RUN pnpm --filter @tao/studio build

FROM nginx:1.29-alpine
COPY deploy/tao/proxy.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /workspace/apps/studio/dist /usr/share/nginx/html
EXPOSE 8080
