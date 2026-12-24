# A site that a tool turns into files (Vite, Astro, Docusaurus, Eleventy...): `npm run build`, then the folder it made is served.
# This file lives in the site's folder on the server, outside the repo. build.env is given to the build as a secret: it is used
# there and never stored in a layer of the image. What the tool writes in the pages (VITE_..., PUBLIC_...) is public.
FROM node:24-alpine AS build
WORKDIR /app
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
    node --env-file=.env.production.local "$(command -v $tool)" run build
# The folder that was made: the first of these with a page in it. To name another one: FOLDER, in the build args of compose.yml.
ARG FOLDER=""
RUN for folder in ${FOLDER:-dist build out _site .output/public dist/client dist/*/browser .vitepress/dist docs/.vitepress/dist public}; do \
      if [ -f "$folder/index.html" ]; then echo "Served: $folder"; mkdir /out && cp -RL "$folder/." /out/; break; fi; \
    done; \
    if [ ! -d /out ]; then echo 'The build made no folder with an index.html. If it has another name, set FOLDER in the build args of compose.yml.' >&2; exit 1; fi
# One page only: a single-page app. It then answers for every address, because only its script knows which ones exist. Not
# wanted? Add a 404.html to the site.
RUN if [ "$(find /out -name '*.html' | wc -l)" -eq 1 ]; then cp /out/index.html /out/200.html; fi

FROM nginx:stable-alpine-slim
COPY <<'EOF' /etc/nginx/nginx.conf
worker_processes 2;
worker_shutdown_timeout 5s;
pid /tmp/nginx.pid;
error_log stderr warn;
events { worker_connections 1024; }
http {
  include mime.types;
  types {
    application/javascript mjs;
    application/manifest+json webmanifest;
  }
  default_type application/octet-stream;
  charset utf-8;
  sendfile on;
  server_tokens off;
  # The proxy already notes the visits.
  access_log off;
  log_not_found off;
  # The disk of the container is read-only, except /tmp.
  client_body_temp_path /tmp/body;
  proxy_temp_path /tmp/proxy;
  fastcgi_temp_path /tmp/fastcgi;
  uwsgi_temp_path /tmp/uwsgi;
  scgi_temp_path /tmp/scgi;
  # The browser asks each time whether a file changed, so a new version shows at once. A name that holds a mark of the
  # content is another file when the content changes: that one is kept for a year.
  map $uri $keep {
    default "public, max-age=0, must-revalidate";
    ~^/_astro/ "public, max-age=31536000, immutable";
    "~^/assets/.+-(?=\w*[A-Z0-9])\w{8}\.(?:js|css|woff2)$" "public, max-age=31536000, immutable";
  }
  server {
    listen {{port}};
    root /site;
    # Without the port of the container in the address.
    absolute_redirect off;
    add_header Cache-Control $keep;
    error_page 404 /404.html;
    location ~ /\.(?!well-known/) { return 404; }
    # A script or an image that is not there is an error, never a page: the checks of a new version rely on it.
    location ~* \.(?:js|mjs|css|map|json|wasm|webmanifest|png|jpe?g|gif|svg|webp|avif|ico|woff2?|ttf|otf|eot|txt|xml|pdf|mp3|mp4|webm)$ { try_files $uri =404; }
    # /about shows about.html, or goes to /about/ when it is a folder: its links are relative to that folder.
    location ~ [^/]$ {
      if (-f $document_root$uri/index.html) { return 301 $uri/$is_args$args; }
      try_files $uri $uri.html /200.html =404;
    }
    # 200.html, when there is one, answers for the addresses that only the browser knows (a single-page app).
    location / { try_files $uri/index.html /200.html =404; }
  }
}
EOF
COPY --from=build /out /site
USER 1000:1000
EXPOSE {{port}}
# Any answer but an error of the server: an API may have nothing on /. The engine reads the pages of the site itself, right after.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --start-interval=1s CMD wget -S -qO /dev/null http://127.0.0.1:{{port}}/ 2>&1 | grep -q "HTTP/[0-9.]* [1-4]"
ENTRYPOINT ["nginx", "-e", "stderr", "-g", "daemon off;"]
