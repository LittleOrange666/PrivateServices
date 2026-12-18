FROM python:3.12-alpine

WORKDIR /app

# apk upgrade 讓 base image 內已裝的套件（例如 zlib）也升到 Alpine 目前的修正版
RUN apk upgrade --no-cache \
    && apk add --no-cache docker-cli docker-cli-compose

COPY tools/requirements.txt /app/

RUN pip3 install --no-cache-dir --upgrade pip \
    && pip3 install --no-cache-dir -r requirements.txt \
    && pip3 uninstall -y setuptools

COPY server.py /app/
COPY modules /app/modules

# 以非 root 執行；Docker API 一律透過 docker-socket-proxy（見 docker-compose.yml），容器內不再有 docker.sock
RUN adduser -D -u 1000 app \
    && mkdir -p /app/data /app/nginx \
    && chown -R app:app /app
USER app

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
