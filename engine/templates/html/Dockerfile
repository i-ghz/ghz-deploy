# A site that is already made of files (HTML, styles, images): nothing is built, the repo is served as it is.
# So visitors can read EVERY file of the repo, except the names that start with a dot and what Dockerfile.dockerignore leaves out.
# This file lives in the site's folder on the server, outside the repo.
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
COPY . /site
USER 1000:1000
EXPOSE {{port}}
# Any answer but an error of the server: an API may have nothing on /. The engine reads the pages of the site itself, right after.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --start-interval=1s CMD wget -S -qO /dev/null http://127.0.0.1:{{port}}/ 2>&1 | grep -q "HTTP/[0-9.]* [1-4]"
ENTRYPOINT ["nginx", "-e", "stderr", "-g", "daemon off;"]
