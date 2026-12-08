# Optional packaging of an already built SAME_ORIGIN=1 web/frontend/dist.
# Use the repository Dockerfile for a full rebuild of OpenVSP from source.
FROM nginx:1.27-alpine
COPY dist/ /usr/share/nginx/html/
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY LICENSE SOURCE.txt /usr/share/nginx/html/
RUN test -s /usr/share/nginx/html/index.html \
    && for f in vsp vsp_worker vspaero vsploads; do \
        test -s "/usr/share/nginx/html/wasm/$f.js" || exit 1; \
        test -s "/usr/share/nginx/html/wasm/$f.wasm" || exit 1; \
    done
EXPOSE 80
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1/healthz || exit 1
