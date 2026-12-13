# Agent backend

本地 Python 服务保存工程会话、设计证据、任务与报告。OpenVSP 可由原生工作进程或浏览器引擎执行，Python 数值计算可在后端独立完成。

在本目录执行：

```sh
uv sync --locked --extra dev
uv run uvicorn app.api.entry:app --reload --port 8765 --ws-max-size 67108864
uv run ruff check app tests ../native_worker
uv run pytest -q
python3 ../../scripts/check-python-cycles.py
python3 ../../scripts/check-contracts.py
```

默认配置读取 `agent/.env`，进程环境优先；所有应用环境变量统一由 `app/config.py` 读取和校验。数据默认位于本目录 `.data`；Docker 和正式
部署通过 `WEBVSP_AGENT_HOME` 指向持久目录。数据库不是测试夹具，测试使用临时目录。

服务启动与停机见 [bootstrap.py](app/bootstrap.py)。[状态归属表](../../docs/architecture/map.md) 区分工程文件、运行记录和分析证据。迁移前备份整个数据目录，恢复时不要混用不同时间的数据库和文件。

完整接口与工具语义见 [Agent 契约](../docs/agent3.md)，部署见
[Docker 手册](../../deploy/docker/README.md)。
