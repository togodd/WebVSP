# Agent run trace：公开 OpenVSP 模型筛选

案例 B 首选 **上游通用双翼段测试机翼 `wing.vsp3`**。模型只包含一件几何，有明确的内段和外段；外段后掠角改动可在俯视图辨认，适合跟踪“找翼段 → 修改 → 读回”。`rect_wing.vsp3` 是通用教学备选，Boeing 777-9X 是多部件民航备选。三者均仅作本地验证，不把第三方模型或编辑后的模型提交到仓库。

## 固定来源、下载与许可

GitHub 上游 `OpenVSP/OpenVSP` 的发布标签 [`OpenVSP_3.55.0`](https://github.com/OpenVSP/OpenVSP/releases/tag/OpenVSP_3.55.0) 指向[完整提交 `5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb`](https://github.com/OpenVSP/OpenVSP/commit/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb)。下表为原始下载字节，非 GitHub HTML 或重新保存后的模型；临时路径在当前机器上有效，复现时优先使用固定链接与 SHA-256。

| 用途 | 固定下载 | 本次临时文件 | 字节数 | SHA-256 |
| --- | --- | --- | ---: | --- |
| 案例 B 首选：通用双翼段翼 | [下载 `wing.vsp3`](https://raw.githubusercontent.com/OpenVSP/OpenVSP/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/src/test/py/tests/wing.vsp3) | [`wing.vsp3`](</tmp/webvsp-trace-models.ajOWhrJ6/wing.vsp3>) | 74,182 | `a7fa70ac6a19bc59067a866d80e9d6b18a1bdd62f22d0a6f7b15b400cd8b0830` |
| 教学备选：矩形翼 | [下载 `rect_wing.vsp3`](https://raw.githubusercontent.com/OpenVSP/OpenVSP/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/src/vsp_aero/examples/rectangle_wing/rect_wing.vsp3) | [`rect_wing.vsp3`](</tmp/webvsp-trace-models.ajOWhrJ6/rect_wing.vsp3>) | 104,468 | `aedd04a946393c37fb9adccd941da03168b8c18bfe35fc1f6eef0e8a2dfcd0df` |
| 多部件民航备选：Boeing 777-9X 示例 | [下载 `Boeing_777-9x_ref.vsp3`](https://raw.githubusercontent.com/OpenVSP/OpenVSP/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/src/vsp_aero/examples/b777/Boeing_777-9x_ref.vsp3) | [`Boeing_777-9x_ref.vsp3`](</tmp/webvsp-trace-models.ajOWhrJ6/Boeing_777-9x_ref.vsp3>) | 882,703 | `38b6c94ce2e854ea4e13b73470df3f2b0c1c35826b1449be9d83ad9829caa8f8` |

- 来源角色：首选由上游[翼面投影测试](https://github.com/OpenVSP/OpenVSP/blob/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/src/test/py/tests/rst_test.py)直接读取；矩形翼由上游[VSPAERO 矩形翼示例](https://github.com/OpenVSP/OpenVSP/blob/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/src/vsp_aero/examples/rectangle_wing/run_wing.py)直接读取；777-9X 来自上游[VSPAERO B777 示例](https://github.com/OpenVSP/OpenVSP/blob/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/src/vsp_aero/examples/b777/run_777.py)；[Boeing 777X 产品页](https://www.boeing.com/commercial/777x)将机型列为商用客机，不是该模型的下载或许可来源。
- 对照[固定提交的 Git tree](https://api.github.com/repos/OpenVSP/OpenVSP/git/trees/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb?recursive=1)核验路径、字节数和 Git blob ID；三件模型的下载分别与 `6c8e05b5a3460427db6f9285f4b7deb4432b0034`、`bdd1703320fe76e4a458a7429e8ae6b87cbfaa4d`、`dd091aa9ce1e2be9d6b42c118c440e0cf5b35adc` 一致。表中另列用于复现的 SHA-256。
- 三个路径沿祖先目录均未发现单独许可/版权公告；可查的许可依据为[同提交的仓库根 NASA Open Source Agreement 1.3](https://github.com/OpenVSP/OpenVSP/blob/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/LICENSE)，本次[许可副本](</tmp/webvsp-trace-models.ajOWhrJ6/LICENSE>)的 SHA-256 为 `380ae9ac8ecce9f00822d74da9fab782d09fbeeafd9d4550355eebb0929c8166`。NOSA §2 给出使用、复制和修改等权利，§3 对分发及署名设有条件。仓库许可不等于对机型名称、品牌或模型有独立授权的确认；不把模型称作公有领域或厂商官方工程数据，不再分发模型。

## 案例 B：识别翼段与调参

`wing.vsp3` 是 XML 格式版本 5，只有一个名称为 `Wing` 的 `Wing` 几何，并在 XZ 平面镜像。运行时返回 3 个翼型站：`XSec_0` 是根部起始站（不是独立翼段），`XSec_1` 是内翼段，`XSec_2` 是外翼段。外翼段的后掠定位 `Sweep_Location=0`，即前缘；不要误选 `Sec_Sweep`（这是另一弦向位置的后掠角）。

| 翼段 | 展长（模型单位） | 前缘后掠 | 上反角 | 扭转角 | 根弦 → 梢弦（模型单位） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 内翼段 `XSec_1` | 5 | 5° | 5° | 0° | 3 → 2.4 |
| 外翼段 `XSec_2` | 15 | 15° | 0° | −5° | 2.4 → 1 |

| 优先级 | 参数目标 | 基线 → 建议值 | 验证重点 |
| --- | --- | --- | --- |
| 首选 | `Wing` / `XSec_2` / `Sweep` | 15° → 25° | 俯视图比较外段前缘；确认内段仍是 5°。 |
| 备选 | `Wing` / `XSec_2` / `Dihedral` | 0° → 6° | 正视图比较外段高度。 |
| 备选 | `Wing` / `XSec_2` / `Twist` | −5° → −2° | 数值读回可靠，视图变化比后掠小。 |
| 备选 | `Wing` / `XSec_2` / `Span` | 15 → 16 | 当前外翼段独立驱动量为展长、根弦、梢弦；面积等衍生量会随几何更新。 |

接入建议：由操作者导入原始模型到 WebVSP 工作区，确认模型哈希；用 `FindGeom("Wing", 0)` 和 `FindParm(geom_id, "Sweep", "XSec_2")` 定位，不硬编码 XML 里的运行时 ID。通过 `GetNumXSec(GetXSecSurf(geom_id, 0))` 核对 3 个站，再记录目标、基线、请求值、读回值及模型修订。案例 B 只改一个量，建议使用现有受控编辑路径；对照值为 **外翼段 15 → 25、内翼段 5 不变**。重复试验先恢复原始模型。若跨工作区或保存后重开，用当前模型重新解析 ID；重新保存的文件不能与上表原始 SHA-256 混用。

## 备选与依赖核验

- **矩形翼（XML v5）：** 一件几何 `WingGeom`（类型 `Wing`），5 个翼型站，`XSec_1`–`XSec_4` 四个等长真实翼段，展长均为 1.25、初始后掠均为 0°。可用 `WingGeom` / `XSec_4` / `Sweep`，0° → 12°。
- **Boeing 777-9X（XML v4）：** 15 件几何，包括机身 `fuselage`、主翼 `Wing`、发动机及风扇、水平尾翼和垂直尾翼、地板和舱门。主翼有 5 个翼型站、4 个真实翼段；精确选择名称 `Wing`，不要按几何类型任取第一个翼。可用 `Wing` / `XSec_4` / `Sweep`，47.58665421336655° → 50°。仅用作多部件定位和可观测性示例，不用于真实飞机工程判断。
- **依赖：** XML 解析只发现内置参数化截面（两份小翼均为内置四位数翼型；Boeing 示例为内置点、圆、椭圆、通用机身截面和四位数翼型），没有文件翼型或文件机身截面。纹理计数为 0，翼型背景图未启用，普通／高级链接块为空，未发现外部资产路径。上游示例 Python 脚本和 VSPAERO 不属于打开或改动此模型的依赖。
- **实测：** 使用本机现有 WebVSP WASM 和无头 Chromium；页面、引擎和模型都由 Playwright 在浏览器内拦截并返回本地字节，未启动 HTTP 服务器。逐个从空白模型导入，确认几何与站数，动态定位到 active 后掠参数，用引擎 `SetParmValUpdate` 写入并 `GetParmVal` 读回，三项后掠均得到目标值且无引擎错误。首选外段后掠改至 25° 时，内段仍为 5°，模型边界的最大 X 坐标从约 5.454 变为 8.429（模型单位），确认几何确实更新。首选的上反角、扭转角、外段展长也逐项写入及读回，分别为 6、−2、16。此次不验证求解器收敛、气动结果或 agent 端到端 trace。
