# 知识库检索离线评测：项目资料与共享参考资料

## 发现与修复

向量检索原先先查项目，再查共享 `reference`，按读取顺序分配向量排名。项目候选一旦填满，相关度更高的共享段落不会进融合候选；历史代次也可能占满向量候选，再被逐条过滤，导致活跃证据返回为空。FTS 精确命中会掩盖这个问题，而无空格的中文短语容易落到向量通道。

[检索实现](../../agent/backend/app/agent3/knowledge.py#L229)现在在同一次 sqlite-vec KNN 查询中，只让当前项目和共享库的**活跃来源**参与 Top-K，并按同一个查询向量的距离排序。FTS、RRF 和模型输入格式不变，不需要重建索引或修改工具接线。

## 前后结果

[可运行评测](../../agent/backend/tests/test_agent3_knowledge_retrieval_eval.py)用临时 SQLite 库、真实 FTS5/sqlite-vec 和固定的 `lexical-trigram` provider。语料是合成的工程知识段落和 12 个无关项目笔记段落，另一个项目放入完全匹配的私有段落用于隔离检查。每条查询预标一个相关来源，以现有 `kb.search` 使用的 `WebVSPVectorStore.similarity_search(k=3)` 取得文档，不调用生成模型。

| 查询 | 预期来源 | 修复前排名 | 修复后排名 |
| --- | --- | ---: | ---: |
| `参考面积定义` | 共享：参考面积口径 | Top 3 无 | 1 |
| `网格收敛检查` | 共享：VSPAERO 网格 | Top 3 无 | 1 |
| `升力曲线斜率` | 共享：气动曲线 | Top 3 无 | 1 |
| `翼展限制` | 项目：候选约束 | 1 | 1 |
| `GetParm` | 项目：读取几何参数 | 1 | 1 |
| `SetParmVal` | 共享：修改几何参数 | 1 | 1 |
| **Hit@1 / Recall@3 / MRR@3** | **6 条查询，每条 1 个相关来源** | **0.500 / 0.500 / 0.500** | **1.000 / 1.000 / 1.000** |

三项指标分别统计首位命中比例、前三命中比例和前三名次倒数的均值；未进入前三记为 0。两版均未返回另一个项目的私有段落。另一个独立夹具将 24 条更近的旧代次向量留在索引中：旧版 Top 1 为空；新版返回活跃第 2 代并校验引用的 `chunk_id`、`source_path`、`generation`、`status` 和 `quote`。主评测同时校验模型输入适配层产出的 `Document` 正文和 `id`，以及 `metadata` 的 `source_id`、`source_path`、`generation`、`status`。

另一项[子串回退回归](../../agent/backend/tests/test_agent3_knowledge_retrieval_eval.py#L100)让 SQLite 保留 FTS 和向量表，但移除测试库向量；查询在正文中是字面子串，而不是完整的 FTS token。修复前，子串命中后生成引用时抛出 `NameError`；传入 `AgentStore` 后，返回本项目活跃第 2 代，且引用指向搬迁后的文件路径，不会返回私有外部来源或历史代次。

这些数据验证的是混合范围向量排名与来源定位，不代表生产语料的整体召回率、生成答案质量或线上延迟；`score` 字段未修改，仍不能当作置信度。

## 技能正文分段

[分段契约](../../agent/backend/app/agent3/skills.py#L153)对已通过权限和 digest 校验的技能正文提供目录。无选择时正文完全不变；给定当前 digest 下的 1-based 索引，只返回对应的 Markdown 片段加目录，代码围栏内的标题不会产生额外索引。位置编号不是跨版本 ID。

[真实内置技能测试](../../agent/backend/tests/test_agent3_skills.py)从临时库按 digest 加载 `aircraft-layout`。选择单翼面站位章节，保留站位规则和 `section_resolution` 回执示例，正文从 17,255 降至 1,371 字符（减少 92.1%；仅正文，不含目录，不是模型 token 指标）。分段是可选按需读取，并不自动改写技能或跳过应遵守的全文规则。

## 复跑

在 `agent/backend` 使用已有的测试虚拟环境。下面的环境变量只对这条命令生效；测试不连接 8090，不读取真实知识库，也不修改模型或用户配置。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 WEBVSP_EMBED_PROVIDER=lexical \
  WEBVSP_AGENT_LLM_API_KEY='' ../.venv/bin/python -m pytest -q -s -p no:cacheprovider \
  tests/test_agent3_knowledge_retrieval_eval.py tests/test_agent3_knowledge.py \
  tests/test_agent3_skills.py
```

要在当前未提交的工作树重放基线，可把旧版模块仅载入同一个测试进程，不覆盖任何文件；未来 `HEAD` 包含本补丁时，将 `HEAD` 换成补丁之前的提交。下面三项知识检索回归在基线中预期失败，并打印排名和指标。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 WEBVSP_EMBED_PROVIDER=lexical \
  ../.venv/bin/python - <<'PY'
import subprocess
import pytest
from app.agent3 import knowledge

original = subprocess.check_output([
    "git", "show", "HEAD:agent/backend/app/agent3/knowledge.py",
])
exec(compile(original, "<baseline knowledge.py>", "exec"), vars(knowledge))
raise SystemExit(pytest.main([
    "-q", "-s", "--tb=short", "-p", "no:cacheprovider",
    "tests/test_agent3_knowledge_retrieval_eval.py",
]))
PY
```
