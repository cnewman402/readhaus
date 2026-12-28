FROM python:3.12-slim

LABEL org.opencontainers.image.title="Readhaus" \
      org.opencontainers.image.description="Your household's library, at home. A friendly front end for Bindery." \
      org.opencontainers.image.source="https://github.com/cnewman402/readhaus"

WORKDIR /app
RUN pip install --no-cache-dir "fastapi==0.115.*" "uvicorn[standard]==0.32.*" "httpx==0.28.*" "itsdangerous==2.2.*"
COPY app.py stack.py ./
COPY static ./static

ENV DATA_DIR=/data LIBRARY_DIR=/books
VOLUME ["/data"]
USER 1000:1000
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8090/healthz',timeout=4)" || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8090", "--proxy-headers", "--forwarded-allow-ips", "*"]
