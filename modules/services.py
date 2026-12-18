from typing import TypedDict, Literal, NotRequired, Union, Required

import docker
from docker.errors import NotFound
from fastapi import HTTPException
from loguru import logger
from python_on_whales import DockerClient

from .data import SessionLocal, ServicesDB
from .docker_policy import validate_docker_config, DockerConfigError

ActivateType = Literal["none", "docker-compose", "docker"]

PresentType = Literal["none", "http", "url"]


class DeviceRequest(TypedDict):
    driver: str
    count: int
    capabilities: list[list[str]]


class VolumeConfig(TypedDict):
    bind: str  # 容器內部的掛載路徑
    mode: Literal['rw', 'ro']  # 讀寫權限：只允許 'rw' 或 'ro'


# 定義重啟策略 (例如: {"Name": "on-failure", "MaximumRetryCount": 5})
class RestartPolicy(TypedDict):
    Name: Literal['no', 'on-failure', 'always', 'unless-stopped']
    MaximumRetryCount: NotRequired[int]  # 僅在 'on-failure' 時有效


# 定義 Ulimit 設定
class Ulimit(TypedDict):
    name: str
    soft: int
    hard: int


# 定義日誌配置
class LogConfig(TypedDict):
    type: str  # 如 'json-file', 'syslog'
    config: NotRequired[dict[str, str]]


class DockerInfo(TypedDict, total=False):
    # 基礎設定
    image: Required[str]
    command: str | list[str]
    # name: str (user should not modify this)
    # detach: bool (user should not modify this)
    remove: bool  # 對應 SDK 的 auto_remove

    # 核心：儲存空間 (Key 是 Host 路徑)
    # 範例: {"/home/user/data": {"bind": "/app/data", "mode": "rw"}}
    volumes: dict[str, VolumeConfig]

    # 網路與環境
    environment: dict[str, str] | list[str]
    ports: dict[str, int | tuple | list]
    network: str
    runtime: str
    device_requests: list[DeviceRequest]

    # 策略與限制
    restart_policy: RestartPolicy
    mem_limit: int | str
    nano_cpus: int
    ulimits: list[Ulimit]
    log_config: LogConfig

    # 權限
    user: str | int
    privileged: bool
    working_dir: str


class DockerComposeInfo(TypedDict):
    filepath: str


class ActivateInfo(TypedDict):
    docker_compose: NotRequired[DockerComposeInfo]
    docker: NotRequired[DockerInfo]


class HttpInfo(TypedDict):
    hostname: str
    port: int
    use_root: NotRequired[bool]

class UrlInfo(TypedDict):
    url: str


class PresentInfo(TypedDict):
    http: NotRequired[HttpInfo]
    url: NotRequired[UrlInfo]


class ServiceInfo(TypedDict):
    activate: ActivateType
    present: PresentType
    activate_info: ActivateInfo
    present_info: PresentInfo


def get_default_service_info() -> ServiceInfo:
    return {
        "activate": "none",
        "present": "none",
        "activate_info": {},
        "present_info": {}
    }


async def update_nginx_conf():
    logger.info("正在更新nginx配置...")
    with open("/app/templates/nginx/default.conf") as f:
        lines = f.readlines()
    place_line = [i for i in range(len(lines)) if "SERVICE_CONFIG_PLACEHOLDER" in lines[i]]
    if len(place_line) == 0:
        logger.error("template error")
        return
    add_lines = []
    db = SessionLocal()
    try:
        services = db.query(ServicesDB).all()
        for service in services:
            if service.host:
                name = service.service_name
                host = service.host
                path = f"/{name}/"
                cur = [
                    f"location {path} {{",
                    "    auth_request /auth-check;",
                    # "    auth_request_set $user_id $upstream_http_x_user_id;",
                    # "    proxy_set_header X-User-ID $user_id;",
                    f"    proxy_pass http://{host}/;",
                    # f"    proxy_redirect / /{name}/;",
                    # f"    sub_filter 'href=\"/' 'href=\"/{name}/';",
                    # f"    sub_filter 'src=\"/' 'src=\"/{name}/';",
                    # "    sub_filter_once off;",
                    # "    sub_filter_types text/html text/css application/javascript;",
                    "    proxy_read_timeout 3600s;",
                    "    proxy_connect_timeout 3600s;",
                    "    proxy_send_timeout 3600s;",
                    "    proxy_buffering off;",
                    "    client_max_body_size 50M;",
                    "    proxy_request_buffering off;",
                    "    proxy_buffer_size 128k;",
                    "    proxy_buffers 4 256k;",
                    "    proxy_busy_buffers_size 256k;",
                    "    proxy_cache off;",
                    "    proxy_redirect off;",
                    "    proxy_http_version 1.1;",
                    "    proxy_set_header Connection 'upgrade';",
                    "    proxy_set_header Upgrade $http_upgrade;",
                    "    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
                    "    proxy_set_header X-Forwarded-Proto $proxy_x_forwarded_proto;",
                    "    proxy_set_header Host $host;",
                    "}"
                ]
                add_lines.extend(cur)
    finally:
        db.close()
    output_lines = lines[:place_line[0]] + ["    " + l + "\n" for l in add_lines] + lines[place_line[0] + 1:]
    with open("/app/nginx/default.conf", "w") as f:
        f.writelines(output_lines)


def restart_nginx():
    DockerClient().container.restart("private_services_nginx")


def check_docker_config(config) -> None:
    """白名單檢查；不通過時回 400 並附上原因。"""
    try:
        validate_docker_config(config)
    except DockerConfigError as e:
        raise HTTPException(status_code=400, detail=str(e))


async def service_on(service: ServicesDB):
    info: ServiceInfo = service.info
    match info["activate"]:
        case "none":
            pass
        case "docker-compose":
            client = DockerClient(compose_files=[info["activate_info"]["docker_compose"]["filepath"]])
            client.compose.up(detach=True)
        case "docker":
            client = docker.from_env()
            name = service.service_name + "_container"
            config = info["activate_info"]["docker"]
            check_docker_config(config)

            try:
                container = client.containers.get(name)
                print(f"容器 {name} 已存在。")
                if container.status != "running":
                    print(f"容器已停止，正在啟動...")
                    container.start()
                else:
                    print(f"容器正在運行中。")

            except NotFound:
                print(f"容器 {name} 不存在，正在建立並執行...")
                client.containers.run(
                    detach=True,
                    name=name,
                    **config
                )


async def service_off(service: ServicesDB):
    info: ServiceInfo = service.info
    match info["activate"]:
        case "none":
            pass
        case "docker":
            client = docker.from_env()
            name = service.service_name + "_container"
            try:
                client.containers.get(name).stop()
            except NotFound:
                raise HTTPException(status_code=400, detail="服務未啟動")


async def service_remove(service: ServicesDB):
    info: ServiceInfo = service.info
    match info["activate"]:
        case "none":
            pass
        case "docker":
            client = docker.from_env()
            name = service.service_name + "_container"
            try:
                container = client.containers.get(name)
                if container.status == "running":
                    container.stop()
                container.remove()
            except NotFound:
                raise HTTPException(status_code=400, detail="服務未啟動")

def is_on(service: ServicesDB):
    info: ServiceInfo = service.info
    match info["activate"]:
        case "none":
            return "none"
        case "docker":
            client = docker.from_env()
            name = service.service_name + "_container"
            try:
                container = client.containers.get(name)
                return container.status
            except NotFound:
                return "none"
    return "none"