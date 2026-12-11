FROM node:24-alpine AS build
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
COPY codzo/platform/assessment_defaults.json /build/codzo/platform/assessment_defaults.json
RUN npm run build

FROM nginx:alpine
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /build/codzo/static/app/ /usr/share/nginx/html/
RUN find /usr/share/nginx/html/assets -type f \
    \( -name '*.js' -o -name '*.css' -o -name '*.json' -o -name '*.svg' -o -name '*.wasm' -o -name '*.txt' \) \
    -exec gzip -k -9 {} \;
EXPOSE 80
