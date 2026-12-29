FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install --no-audit --no-fund; fi
COPY . .
RUN npm run build
FROM nginx:1.28-alpine
RUN apk add --no-cache apache2-utils python3 su-exec
COPY session_auth.py /opt/xcache/session_auth.py
RUN chmod 644 /opt/xcache/session_auth.py
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY auth-proxy.conf /etc/nginx/xcache-auth-proxy.conf
COPY auth.sh /docker-entrypoint.d/40-dashboard-auth.sh
RUN chmod 644 /etc/nginx/conf.d/default.conf /etc/nginx/xcache-auth-proxy.conf && chmod 755 /docker-entrypoint.d/40-dashboard-auth.sh
COPY --from=build /app/dist /usr/share/nginx/html
RUN chmod -R a+rX /usr/share/nginx/html
EXPOSE 8080
