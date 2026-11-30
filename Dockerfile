FROM node:24-bookworm-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS build
WORKDIR /app
COPY package*.json .npmrc ./
RUN npm ci --ignore-scripts
COPY tsconfig.json vite.config.ts server.js ./
COPY static ./static
COPY src ./src
RUN npm run check && npm run build

FROM node:24-bookworm-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS runtime
WORKDIR /app
ENV NODE_ENV=production HOST=0.0.0.0 PORT=3000 ENGINE_URL=http://engine:8000 ADDRESS_HEADER="" XFF_DEPTH=1 BODY_SIZE_LIMIT=12M
COPY package*.json .npmrc ./
RUN npm ci --omit=dev --ignore-scripts
COPY --chown=node:node --from=build /app/build ./build
COPY --chown=node:node --from=build /app/server.js ./server.js
USER node
EXPOSE 3000
CMD ["node", "server.js"]
