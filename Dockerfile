FROM node:24-alpine
WORKDIR /app
COPY package.json server.mjs customize.json* customize.*.svg customize.*.png ./
COPY lib ./lib
COPY routes ./routes
COPY public ./public
COPY scripts ./scripts
RUN mkdir -p /data && chown node:node /data
USER node
ENV NODE_ENV=production HOST=0.0.0.0 PORT=8787 DATABASE=/data/analytics.db
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD wget -qO- http://127.0.0.1:8787/api/me >/dev/null || exit 1
CMD ["node", "server.mjs"]
