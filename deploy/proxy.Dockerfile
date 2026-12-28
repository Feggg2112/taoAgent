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
ARG TAO_DEVTOOLS=0
RUN if [ "$TAO_DEVTOOLS" = "1" ]; then \
      pnpm --filter @tao/studio typecheck && TAO_DEVTOOLS=1 pnpm --filter @tao/studio exec vite build --mode devtools; \
    else pnpm --filter @tao/studio build; fi

FROM nginx:1.29-alpine
COPY deploy/proxy.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /workspace/apps/studio/dist /usr/share/nginx/html
EXPOSE 8080
