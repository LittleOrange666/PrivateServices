"""docker 啟動設定的白名單檢查。

管理介面讓 admin 以任意設定建立容器，等於握有 Docker 主機的控制權；
這裡只放行管理服務需要的欄位，並擋掉能逃出容器的設定（privileged、host 網路、
任意主機目錄掛載等）。不在白名單內的欄位一律拒絕。
"""
import os
import posixpath
import re
from typing import Any

ALLOWED_KEYS = {
    "image", "command", "remove", "volumes", "environment", "ports", "network",
    "runtime", "device_requests", "restart_policy", "mem_limit", "nano_cpus",
    "ulimits", "log_config", "user", "privileged", "working_dir",
}

ALLOWED_RUNTIMES = {"runc", "nvidia"}
ALLOWED_DEVICE_DRIVERS = {"", "nvidia"}
ALLOWED_RESTART_POLICIES = {"no", "on-failure", "always", "unless-stopped"}

_NAMED_VOLUME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_DRIVE = re.compile(r"^[A-Za-z]:(/|$)")


class DockerConfigError(ValueError):
    pass


def _normalize_host_path(path: str) -> str | None:
    """把主機路徑正規化成正斜線、無結尾斜線的形式（Windows 路徑轉小寫）；不是絕對路徑時回傳 None。"""
    p = path.replace("\\", "/")
    if ".." in p.split("/"):
        raise DockerConfigError(f"掛載路徑不可包含 '..'：{path}")
    if _DRIVE.match(p):
        p = p.lower()  # Windows 路徑不分大小寫
    elif not p.startswith("/"):
        return None
    p = posixpath.normpath(p)
    if _DRIVE.match(p) and len(p) == 2:
        p += "/"
    return p


def allowed_volume_roots() -> list[str]:
    """讀 ALLOWED_VOLUME_ROOTS（以 ; 分隔）。整顆磁碟或 / 這種過寬的根目錄會被忽略。"""
    roots = []
    for raw in os.getenv("ALLOWED_VOLUME_ROOTS", "").split(";"):
        raw = raw.strip()
        if not raw:
            continue
        p = _normalize_host_path(raw)
        if p is None or p == "/" or re.fullmatch(r"[a-z]:/", p):
            continue
        roots.append(p)
    return roots


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _check_volumes(volumes: Any) -> None:
    if not isinstance(volumes, dict):
        raise DockerConfigError("volumes 必須是物件")
    roots = allowed_volume_roots()
    for host, conf in volumes.items():
        if not isinstance(host, str) or not host:
            raise DockerConfigError("volumes 的主機路徑必須是字串")
        if not isinstance(conf, dict) or set(conf) - {"bind", "mode"}:
            raise DockerConfigError(f"volumes[{host}] 只能有 bind 與 mode")
        bind = conf.get("bind")
        if not isinstance(bind, str) or not bind.startswith("/"):
            raise DockerConfigError(f"volumes[{host}].bind 必須是容器內的絕對路徑")
        if conf.get("mode", "rw") not in ("rw", "ro"):
            raise DockerConfigError(f"volumes[{host}].mode 只能是 rw 或 ro")

        norm = _normalize_host_path(host)
        if norm is None:
            if not _NAMED_VOLUME.match(host):
                raise DockerConfigError(f"無效的 volume 名稱：{host}")
            continue  # named volume
        if "docker.sock" in norm:
            raise DockerConfigError("不可掛載 docker.sock")
        if not any(_under(norm, r) for r in roots):
            allowed = "、".join(roots) if roots else "（未設定 ALLOWED_VOLUME_ROOTS，不允許掛載主機目錄）"
            raise DockerConfigError(f"主機路徑 {host} 不在允許的目錄內：{allowed}")


def _check_ports(ports: Any) -> None:
    if not isinstance(ports, dict):
        raise DockerConfigError("ports 必須是物件")
    for container_port, binding in ports.items():
        if not re.fullmatch(r"\d+(/(tcp|udp|sctp))?", str(container_port)):
            raise DockerConfigError(f"無效的容器 port：{container_port}")
        items = binding if isinstance(binding, list) else [binding]
        for b in items:
            if b is None or isinstance(b, int):
                continue
            if isinstance(b, (list, tuple)) and len(b) in (1, 2) and isinstance(b[-1], int):
                continue
            if isinstance(b, str) and b.isdigit():
                continue
            raise DockerConfigError(f"無效的主機 port 設定：{container_port} → {b}")


def _check_device_requests(reqs: Any) -> None:
    if not isinstance(reqs, list):
        raise DockerConfigError("device_requests 必須是陣列")
    for r in reqs:
        if not isinstance(r, dict) or set(r) - {"driver", "count", "capabilities", "device_ids"}:
            raise DockerConfigError("device_requests 只能有 driver、count、capabilities、device_ids")
        if r.get("driver", "") not in ALLOWED_DEVICE_DRIVERS:
            raise DockerConfigError(f"不允許的 device driver：{r.get('driver')}")


def validate_docker_config(config: Any) -> None:
    """不符合白名單時丟出 DockerConfigError（訊息可直接顯示給使用者）。"""
    if not isinstance(config, dict):
        raise DockerConfigError("docker 設定必須是物件")
    extra = set(config) - ALLOWED_KEYS
    if extra:
        raise DockerConfigError(f"不允許的 docker 設定欄位：{', '.join(sorted(extra))}")
    if not isinstance(config.get("image"), str) or not config["image"].strip():
        raise DockerConfigError("必須指定 image")

    if config.get("privileged"):
        raise DockerConfigError("不允許特權模式（privileged）")

    network = config.get("network")
    if network is not None:
        if not isinstance(network, str):
            raise DockerConfigError("network 必須是字串")
        if network == "host" or network.startswith("container:"):
            raise DockerConfigError(f"不允許的網路模式：{network}")

    runtime = config.get("runtime")
    if runtime not in (None, "") and runtime not in ALLOWED_RUNTIMES:
        raise DockerConfigError(f"不允許的 runtime：{runtime}（只能是 {', '.join(sorted(ALLOWED_RUNTIMES))}）")

    policy = config.get("restart_policy")
    if policy is not None:
        if not isinstance(policy, dict) or policy.get("Name") not in ALLOWED_RESTART_POLICIES \
                or set(policy) - {"Name", "MaximumRetryCount"}:
            raise DockerConfigError("無效的 restart_policy")

    log_config = config.get("log_config")
    if log_config is not None and (not isinstance(log_config, dict) or set(log_config) - {"type", "config"}):
        raise DockerConfigError("log_config 只能有 type 與 config")

    if "volumes" in config:
        _check_volumes(config["volumes"])
    if "ports" in config:
        _check_ports(config["ports"])
    if "device_requests" in config:
        _check_device_requests(config["device_requests"])
