# A Node server (Express, Fastify, NestJS, Nuxt...): its packages, `npm run build` if package.json has that script, then its start script.
# This file lives in the site's folder on the server, outside the repo. build.env is given to the build as a secret: it is used
# there and never stored in a layer of the image.
FROM node:24-alpine
WORKDIR /app
# A package that has to be compiled needs this line: RUN apk add --no-cache python3 make g++
COPY package.json package-lock.json* pnpm-lock.yaml* pnpm-workspace.yaml* yarn.lock* .npmrc* ./
RUN if [ -f pnpm-lock.yaml ]; then corepack enable && pnpm install --frozen-lockfile; \
    elif [ -f yarn.lock ]; then corepack enable && yarn install --frozen-lockfile; \
    elif [ -f package-lock.json ]; then npm ci --no-audit --no-fund; \
    else echo 'No lock file in the repo: the versions that would be installed are not the ones you tried. Run npm install, then commit package-lock.json.' >&2; exit 1; fi
ENV NODE_ENV=production
COPY . .
# Docker does not see that the content of a secret changed. This argument does change with it: the engine gives a mark of
# build.env that says nothing about the values, and everything from here is done again.
ARG SITES_BUILD_ENV=""
# Tools that read .env files find build.env there. The others get the same variables from Node.
RUN --mount=type=secret,id=buildenv,target=/app/.env.production.local \
    : "$SITES_BUILD_ENV"; tool=npm; \
    if [ -f pnpm-lock.yaml ]; then corepack enable; tool=pnpm; fi; \
    node --env-file=.env.production.local "$(command -v $tool)" run --if-present build
# npm writes its own notes there: the rest of the disk is read-only.
ENV npm_config_cache=/tmp/npm npm_config_update_notifier=false
USER node
# PORT is in compose.yml. The app must listen on it, and not only on 127.0.0.1.
# Any answer but an error of the server: an API may have nothing on /. The engine reads the pages of the site itself, right after.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --start-interval=1s CMD wget -S -qO /dev/null "http://127.0.0.1:$PORT/" 2>&1 | grep -q "HTTP/[0-9.]* [1-4]"
# The server that Astro or Nuxt made, else the script "start:prod" of package.json, else "start".
CMD ["sh", "-c", "for server in dist/server/entry.mjs .output/server/index.mjs; do [ ! -f $server ] || exec node $server; done; if grep -q '\"start:prod\"' package.json; then exec npm run start:prod; fi; exec npm start"]
