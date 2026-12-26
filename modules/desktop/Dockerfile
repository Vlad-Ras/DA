FROM node:22-bookworm-slim AS base
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .

FROM base AS test
RUN npm run typecheck && npm test

FROM test AS build
RUN npm run build:app

FROM build AS runtime
RUN chown -R node:node /app
USER node
EXPOSE 4173
CMD ["npx", "vite", "preview", "--host", "0.0.0.0", "--port", "4173"]
