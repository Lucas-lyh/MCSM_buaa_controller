# MCSM Controller

一个用于 MCSManager 的第三方轻量控制台。管理员在本应用里保存 MCSM 面板地址和管理员 API Key，并给唯一普通用户分配具体实例的启动、停止、重启、终止、自动重启权限。普通用户登录本应用后无需知道 MCSM 凭证即可查看状态和执行授权操作。

## 运行

```bash
uv run uvicorn main:app --reload
```

打开 http://127.0.0.1:8000 后先进入 `/setup` 创建本应用管理员，再到 `/admin` 配置 MCSM。

## 说明

- MCSM API Key 会按当前需求明文保存在本地 `mcsm_controller.db`。
- MCSM 请求会自动携带 `apikey` 查询参数，以及官方文档要求的 `X-Requested-With` 和 `Content-Type` 请求头。
- v1 只支持实例状态查看，以及启动、停止、重启、终止、自动重启。
- 自动重启流程：未运行时直接启动；运行中时先停止，等待 20 秒仍未停止则终止，然后再启动。

## 测试

```bash
uv run pytest
```
