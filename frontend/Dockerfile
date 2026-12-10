FROM node:22-alpine
WORKDIR /app
COPY package.json package-lock.json tsconfig.json vite.config.ts index.html ./
COPY src ./src
RUN npm ci
EXPOSE 5173
CMD ["npm","run","dev"]
