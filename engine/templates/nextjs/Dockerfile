# A Next.js app with npm, pnpm or yarn, and its lock file: without one, a build would take whatever was published that day. This file lives in the site's folder on the server, outside the repo.
# build.env is given to `next build` as a build secret: it is used there and never stored in a layer of the image.
# Folders of the repo that are not the site (backend, docs) go in Dockerfile.dockerignore: they never enter the build.
# Two folders stay on the server between builds (--mount=type=cache) and never enter the image: the packages already
# downloaded, and what Next.js compiled last time. The engine gives each site its own.
# The stages deps, prod and build have these names in the times at the end of the build log.
FROM node:24-alpine AS deps
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json* pnpm-lock.yaml* pnpm-workspace.yaml* yarn.lock* .npmrc* ./
# The lock file holds the mark of each package, and the three tools check it: a download kept from before is the same one.
RUN --mount=type=cache,id=packages,target=/packages \
    if [ -f pnpm-lock.yaml ]; then corepack enable && pnpm install --frozen-lockfile --store-dir /packages/pnpm; \
    elif [ -f yarn.lock ]; then corepack enable && YARN_CACHE_FOLDER=/packages/yarn yarn install --frozen-lockfile; \
    elif [ -f package-lock.json ]; then npm ci --no-audit --no-fund --cache /packages/npm; \
    else echo 'No lock file in the repo: the versions that would be installed are not the ones you tried. Run npm install, then commit package-lock.json.' >&2; exit 1; fi

# What the app needs while running. On its own, so it is reused as is until the lock file changes. Installed at the same time as
# deps: npm and pnpm can share their downloads then, yarn cannot.
FROM node:24-alpine AS prod
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json* pnpm-lock.yaml* pnpm-workspace.yaml* yarn.lock* .npmrc* ./
RUN --mount=type=cache,id=packages,target=/packages \
    if [ -f pnpm-lock.yaml ]; then corepack enable && pnpm install --frozen-lockfile --prod --store-dir /packages/pnpm; \
    elif [ -f yarn.lock ]; then corepack enable && YARN_CACHE_FOLDER=/packages/yarn-prod yarn install --frozen-lockfile --production; \
    elif [ -f package-lock.json ]; then npm ci --omit=dev --no-audit --no-fund --cache /packages/npm; \
    else echo 'No lock file in the repo: the versions that would be installed are not the ones you tried. Run npm install, then commit package-lock.json.' >&2; exit 1; fi

# On top of deps: node_modules is not copied, and pnpm is not downloaded again.
FROM deps AS build
ENV NEXT_TELEMETRY_DISABLED=1 NODE_ENV=production
COPY . .
# Docker does not see that the content of a secret changed. This argument does change with it: the engine gives a mark of
# build.env that says nothing about the values, and everything from here is done again.
ARG SITES_BUILD_ENV=""
# The compiled code holds values of build.env: with other values, the mark in its id gives an empty folder. It is also emptied
# when Node, the packages or the settings at the root changed, and after a build that failed or was cut. Only what is made from
# the code is kept: an answer that a page got from another server (fetch-cache) would show old content. In .rscinfo is the key of
# the server actions: compiled code depends on it, and Next.js makes a new one every 14 days.
RUN --mount=type=secret,id=buildenv,target=/app/.env.production.local \
    --mount=type=cache,id=next-${SITES_BUILD_ENV},target=/app/.next/cache,sharing=locked \
    : "$SITES_BUILD_ENV"; cd .next/cache \
    && made_with="$(node --version) $(cd /app && cat *.json *lock* *.config.* .*rc* patches/* 2>/dev/null | sha256sum)" \
    && if [ "$(cat made-with 2>/dev/null)" != "$made_with" ]; then find . -mindepth 1 -delete; fi \
    && find . -mindepth 1 -maxdepth 1 ! -name webpack ! -name turbopack ! -name .tsbuildinfo ! -name .rscinfo -exec rm -rf {} + \
    && cd /app \
    && if [ -f pnpm-lock.yaml ]; then pnpm run build; else npm run build; fi \
    && echo "$made_with" > .next/cache/made-with
# Only what `next start` reads. An app that reads other folders of its repo while running names them in EXTRA
# (build args in compose.yml), for instance EXTRA: "content messages".
ARG EXTRA=""
RUN mkdir -p /out public .next/cache .next/server/route-cache \
    && for f in package.json next.config.* tsconfig.json $EXTRA; do if [ -e "$f" ]; then cp -a "$f" /out/; fi; done

FROM node:24-alpine
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
# From what changes least to what changes each time: a layer whose files did not change is not written again.
COPY --from=prod /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/public ./public
COPY --from=build --chown=node:node /out ./
COPY --from=build --chown=node:node /app/.next ./.next
USER node
EXPOSE 3000
# Any answer but an error of the server: an API may have nothing on /. The engine reads the pages of the site itself, right after.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --start-interval=1s CMD wget -S -qO /dev/null http://127.0.0.1:3000/ 2>&1 | grep -q "HTTP/[0-9.]* [1-4]"
CMD ["node_modules/.bin/next", "start", "-p", "3000"]
