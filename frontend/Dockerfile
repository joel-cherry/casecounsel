# Next.js dev server for the CaseCounsel UI (milestone 5).
FROM node:22-alpine

WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

# Install dependencies first so Docker caches this layer between code changes.
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

EXPOSE 3000
# webpack, not Turbopack: only webpack can poll for file changes made on Windows (D-039).
CMD ["npm", "run", "dev:docker"]
