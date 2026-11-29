# Agent backend

本地 Python 服务保存工程会话、设计证据、任务与报告。OpenVSP 的操作通过 WebSocket
转发到浏览器中的引擎，Python 数值计算可在后端独立完成。

在本目录执行：

```sh
uv sync --locked --extra dev
uv run uvicorn app.api.entry:app --reload --port 8765 --ws-max-size 67108864
uv run ruff check app tests
uv run pytest -q
python ../../scripts/check-python-cycles.py
```

默认配置读取 `agent/.env`，进程环境优先。数据默认位于本目录 `.data`；Docker 和正式
部署通过 `WEBVSP_AGENT_HOME` 指向持久目录。数据库不是测试夹具，测试使用临时目录。

代码入口：`api/main.py` 组装应用，`bootstrap.py` 管理资源生命周期；`api/routers/`
提供工程、文件、任务及主机桥路由。`agent3/routes/` 管理线程、资源、provider 和报告，
`agent3/design/`、`engineering/` 实现工具，`persistence/` 分担仓储职责。
`app/engineering/` 保存纯计算，`agent3/evidence.py` 提供 Inspector、验证器和报告共用的
只读证据视图。

SQLite 连接统一启用外键、WAL、busy timeout，并在事务退出时关闭。迁移先备份，升级期间
保留数据；未来版本拒绝打开。应用停机取消运行、关闭队列、主机、任务线程和 checkpointer。

完整接口与工具语义见 [Agent 契约](../docs/agent3.md)，部署见
[Docker 手册](../../deploy/docker/README.md)。
