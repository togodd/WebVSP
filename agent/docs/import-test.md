# 外部资源导入测试记录

目标：验证两件事——公开的**标准 Agent Skills** 能否直接导入，以及导入的**知识库文档、Skills** 在真实对话里是否生效（而不只是存进去）。

环境：本地 Agent 3.0（SQLite + FTS5），项目 `skills-import`，页面未连接（不需要 OpenVSP 就能测技能与检索）。

## 1. 标准 Skills 导入

来源：[anthropics/skills](https://github.com/anthropics/skills)（公开仓库，19 个技能包）。

做法：`git clone --depth 1` 后，逐个 `POST /api/agent3/skills/install`，不修改任何文件。

| 结果 | 数量 | 说明 |
|---|---:|---|
| 导入成功 | 19 / 19 | `academy-guide`、`pdf`、`docx`、`xlsx`、`pptx`、`skill-creator`、`mcp-builder`、`webapp-testing`、`claude-api` 等 |
| 失败 | 0 | — |

### 第一次尝试暴露的真实缺陷

首轮 3 个技能被**错误解析**：

```text
academy-guide → description: ">"
```

原因：这些 SKILL.md 用 YAML 块标量写多行描述：

```yaml
description: >
  Stop and check this skill before finishing any reply...
```

原解析器只按第一个 `:` 切分，把 `>` 当成描述文本。修复后支持 `>`、`|`、`>-`、`|-` 四种块标量，并支持引号与逗号分隔的 `allowed-tools`。

修复后重新导入，19 个全部通过，描述完整可读。

### 一个必须说明的结论

19 个标准技能**没有一个声明 `allowed-tools`**。它们靠 `scripts/` 目录里的脚本工作（如 `docx/scripts/`、`pdf/scripts/`、`webapp-testing/scripts/`）。

这意味着：

- 本项目的“安装即不授权”规则对这些技能没有实际约束力——它们本来就不请求工具；
- 但它们的脚本**也不会自动运行**，因为本项目只把 SKILL.md 正文作为方法提示注入，脚本必须显式经工具网关调用；
- 也就是说：**格式兼容已经验证，能力兼容还没有**。这些技能期望的 `bash`/文件工具在本项目尚未开放。

## 2. 知识库导入

来源与授权：

- [NASA Glenn：Beginner's Guide to Aeronautics](https://www1.grc.nasa.gov/beginners-guide-to-aeronautics/)（美国政府作品，公有领域）→ 转成 markdown，21 个分块；
- [Wikipedia：Lift (force)](https://en.wikipedia.org/wiki/Lift_(force))（CC BY-SA）→ 转成 markdown，120 个分块。

导入结果：

```text
/tmp/nasa-bga.md  g1 active
/tmp/lift.md      g2 active
```

检索实测（问题：“检索知识库里关于参考面积和迎角的内容，给出来源页码”）：

```text
call kb.search {'query': '参考面积 迎角 reference area angle of attack'}
result 找到 5 段资料
ANSWER: 来源均为 /tmp/lift.md
  第 57 页：对称翼型在零迎角时升力为零…
  第 58 页：升力随迎角增大而增大，并在某一迎角达到最大值…
  关于参考面积：本次 5 条结果没有一条涉及，因此我没有来源可引用，不做陈述。
```

这段回答符合预期：**有来源就引用页码，没检索到就明说证据不足**，没有编造。

### 顺带修掉的一个检索缺陷

第一次同题检索返回 **0 段**。原因是 FTS5 只匹配完整词元，而问题是一句中文长句。已加入同项目、同 active 状态范围内的子串回退，避免把“没匹配上”误报成“知识库没有内容”。

## 3. 模型（几何资产）

来源：本仓库自带的 OpenVSP 示例模型（`examples/vspaero_ex/`）。

```text
Swept_Wing_TR1208  r1  m
eCRM-002           r1  m
```

只登记了元数据（名称、版本、单位、artifact 路径），**没有**接入缩略图、依赖或跨项目共享——这部分仍是接口层。

## 4. Skill 是否真的影响回答

启用 `aero-review`（自写控制技能，声明 `allowed-tools: analysis.status kb.search`）后提问：“按 aero-review 技能的要求，说明你会如何检查一次扫描结果”。

回答逐条命中技能正文：

```text
1. 先用 analysis.status 读取该次作业状态，绝不混用其他作业的 sweep
2. 核对参考面积是否记录；缺失就指出缺口，不做排序结论
3. CL 范围不覆盖巡航 CL 时，回答“证据不足”而不是排名
4. 用 kb.search 检索并引用来源路径
当前启用的技能：仅 aero-review 一项
```

### 这里也修了一个缺陷

第一次提问时，Agent 完全没有提技能——因为启用的技能只存在数据库里，**没有进入模型上下文**。现已把已启用技能的名称、描述和较小正文注入系统提示（大正文仍按需 `skill.load`），并设置了总预算。

## 5. 按“只用 Python”重新整理

按新的约束，标准技能被全部移除：

- 它们依赖 `scripts/` 里的 Python 之外的东西（`web-artifacts-builder` 用 `.sh`，`pptx`/`claude-api` 用 JS，`algorithmic-art` 用浏览器 JS）；
- 其中 Python 脚本也多数依赖 `python-docx`、`pypdf`、`openpyxl` 等页面里没有的库；
- 它们都不是飞机设计方法。

数据库里原有 20 条技能记录已清空。新增安装校验：

```text
允许：.md .txt .json .yaml .csv .py
拒绝：.sh .bash .ps1 .js .mjs .ts .rb .go .rs .c .exe .bat
拒绝：shebang 不是 python 的 .py
```

### 自建的三个飞机设计技能

| 技能 | 脚本 | 输入 | 输出 |
|---|---|---|---|
| `wing-sizing-check` | `check.py` | MTOW、面积、翼展、巡航速度 | 翼载、展弦比、所需 CL、失速速度、失速裕度、判据 |
| `vspaero-result-audit` | `audit.py` | 扫描 cases + sref + required_cl | `usable / needs_resweep / unusable` 与逐条问题 |
| `mass-budget-check` | `check.py` | MTOW、空重、能源、载荷、航电 | 闭合误差、能源占比、余量、判据 |

三个脚本只用标准库（`json`、`math`），参数名支持常见同义词，所以模型用 `takeoff_mass_kg` 或 `mtow_kg` 都能跑。

### 真实运行验证

先在本地 Python 跑通，再在页面 Pyodide 里跑同一份脚本：

```text
本地      {"aspect_ratio": 9.991, "stall_speed_mps": 9.762, "verdict": "pass"}
Pyodide   {"aspect_ratio": 9.991, "stall_speed_mps": 9.762, "verdict": "pass"}
```

再走完整 Agent 路径（模型选择 `skill.run` → 审批 → 页面执行 → 回读）：

```text
call skill.run {"skill":"wing-sizing-check","script":"check.py","args":{...}}
APPROVAL skill.run
RESULT {"verdict":"pass","aspect_ratio":9.991,...}
ANSWER: 翼载 70.05 N/m²（7.143 kg/m²）、AR 9.99、CL 0.593、失速 9.76 m/s、裕度 1.423
```

### 期间修掉的三处缺陷

1. `skill.run` 最初把脚本直接 `exec`，脚本的 `if __name__ == "__main__":` 块去读 stdin，页面报 `[Errno 29] I/O error`。改为在新命名空间执行，`__name__` 设为 `skill.<name>`。
2. 页面以 exec 模式运行，最后一个表达式不会作为返回值；改为脚本 `print(json.dumps(result))`，后端解析 stdout。
3. 模型看不到技能有哪些脚本，会猜 `wing_sizing_check.py`。现在系统提示里列出 `[scripts: check.py]`，且单脚本技能在名字写错时自动纠正。

## 结论与限制

已经验证：

- 标准 SKILL.md 格式（含 YAML 块标量）可导入；
- 知识库带来源、带页码、跨项目隔离、无证据会明说；
- 启用的技能会实际改变回答行为。

尚未验证或未支持：

- 标准技能的 `scripts/` 实际执行（缺 bash 与文件工具）；
- 大技能（如 `claude-api`，105 KB 正文）的按需加载与上下文预算控制；
- 夹具是固定四项结构检查，不针对每个技能定制；
- 导入的技能记录指向 `/tmp`，重启机器后会失效。
