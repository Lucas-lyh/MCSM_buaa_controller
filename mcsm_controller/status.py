STATUS_BUSY = "-1"
STATUS_STOPPED = "0"
STATUS_STOPPING = "1"
STATUS_STARTING = "2"
STATUS_RUNNING = "3"

STATUS_LABELS = {
    STATUS_BUSY: "维护中",
    STATUS_STOPPED: "未运行",
    STATUS_STOPPING: "停止中",
    STATUS_STARTING: "启动中",
    STATUS_RUNNING: "运行中",
}


def status_label(status: object) -> str:
    if status is None:
        return "未知"
    return STATUS_LABELS.get(str(status), str(status) or "未知")


def normalize_status(status: object) -> str:
    if status is None:
        return "unknown"
    value = str(status)
    return value if value else "unknown"
