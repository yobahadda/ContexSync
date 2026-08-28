FROM node:22-slim

WORKDIR /app
COPY package.json ./
RUN npm install

COPY . .

EXPOSE 8081
CMD ["npx", "tsx", "src/http.ts"]
