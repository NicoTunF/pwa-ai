# --- Etapa 1: compila la app (Nuxt genera .output, que ya trae todo lo necesario) ---
FROM node:22-slim AS build

WORKDIR /app

COPY . .
RUN npm ci && npm run build

# --- Etapa 2: imagen final, solo con la app compilada ---
FROM node:22-slim

ENV NODE_ENV=production \
    HOST=0.0.0.0 \
    PORT=3000

WORKDIR /app

COPY --from=build /app/.output ./.output

EXPOSE 3000

USER node

CMD ["node", ".output/server/index.mjs"]
