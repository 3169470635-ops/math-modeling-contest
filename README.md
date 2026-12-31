# 数学建模竞赛助手

**v5.8.1+local.12** · 已安装的技能名为 `$math-modeling-contest`。支持国赛、五一赛、美赛及其他数学建模竞赛。当届题面、模板和补充通知决定实际格式。

## 安装到新环境

将此仓库克隆到 Codex 的 skills 目录下，文件夹名建议为 math-modeling-contest。已有同名技能时先核对版本，避免重复安装。进入仓库目录，在独立的 Python 环境中执行以下命令。

```bash
python -m pip install -r scripts/requirements-docx.txt -r scripts/requirements-figures.txt openpyxl
python -m unittest discover -s tests
python scripts/audit_figures.py doctor
```

本仓库提供技能源码、测试、模板和科研绘图模块。机器专用依赖、个人比赛成稿、损坏的旧Word模板、获奖论文PDF和第三方 figures4papers 参考样例未随仓库发布。引用旧资料的索引仅供定位，使用时以实际提供的题面与模板为准。两个 LaTeX 脚本改为通过当前用户目录查找 MiKTeX。

绘图模块来自 [nature-skills](https://github.com/Yuan1z0825/nature-skills)，保留[原许可](vendor/nature-skills/LICENSE)及[第三方来源说明](vendor/nature-skills/nature-figure/assets/figures4papers/THIRD_PARTY_NOTICES.md)。

## 快速开始

在有题目和附件的项目里发出以下请求。若只做一问、只审稿或按工单修订，直接使用[分场景调用示例](templates/prompt_template.md)。

```text
请使用 $math-modeling-contest，以 Autopilot + Championship 模式完成本项目的数学建模赛题。
先确定可行基线与验证方法，再检验新方案在相同条件下能否改善实际决策。
逐问复算关键结果，核对图表、论文和官方结果表。按当届要求单独整理提交目录，保留原件和复现材料，说明尚未核实的部分。
```

- `Autopilot` 自主完成约定范围。希望先确认模型时，改用 `Manual checkpoint` 并指定暂停点。
- `Standard` 为默认深度。`Fast` 优先可行方案及必要核验，`Championship` 追加简化对照、边界与反例检验，重点审查会改变答案的主张。
- 已经安装本地版时无需重新下载。迁移时保留整个技能目录及依赖和许可，同一环境保留一个同名入口。涉及系统字体、求解器或Office导出时，在新环境单独验证。

## 本版更新

| 使用场景 | 变化 |
|---|---|
| 开始或续做 | 区分选题、整题、单问、只读审稿、指定版本修订与打包。取消旧模板中的固定文献数量、字数和自动清理指令。 |
| 检验模型改进 | 先确定指标方向、基线、验证样本和失败判据。重复实验可按实例和种子配对，分开列出失败、缺失、预算不等及有效配对。 |
| 论文预检 | 英文稿与局部稿无需凑齐中文摘要、公式和表格。页数以渲染稿为准，保留显式字数限制及缺图、未闭合公式检查。 |
| 终稿复核 | 按文件类型和SHA-256核对实际交付件与渲染记录，支持改名后的同一份副本。句末标点不再导致数字核对误报。 |
| 交付 | 可排除内部清单。隐私检索词不写入发布清单，检查输出名和压缩包成员名。关闭文本隐私扫描仍检查压缩包结构。 |
| 本地维护 | 清理58个旧修补和单题脚本。保留绘图模块、依赖、现用模板和兼容脚本。 |

## 模型比较

在已有运行清单中同时添加 `"baseline": "A"` 与 `"objective_direction": "min"` 或 `"max"`。详见[实验字段和配对统计](references/computational-experiment-guide.md)。以下命令从技能目录运行，示例路径按项目替换。

```bash
python scripts/experiment_contract_check.py experiment.json --output comparison.json
```

## 论文生成

```bash
# 1. 写 Markdown 草稿（LaTeX 公式 + [FIGURE:] 占位符）
# 2. 一键生成 DOCX
python scripts/build_docx.py draft.md output.docx
# 3. 渲染并检查公式、表格、图片、分页、编号和引用；只补真正缺失的推导或证据
```

> 新建论文默认使用 `scripts/build_docx.py`，不把 Pandoc 作为主路线；修改既有 DOCX 时按范围使用原位编辑或受控的 `python-docx` 流程，并在最终渲染稿上复核。

## 封版检查与提交文件夹

```bash
# DOCX 静态预检：格式离群和图表题注顺序默认给出警告
python scripts/final_vfy.py paper.docx --style-audit --caption-audit --json

# 已确认正文样式和编号规则后，可将异常提升为失败
python scripts/final_vfy.py paper.docx --fail-on-style-outliers --fail-on-caption-order --json

# 按明确的上传清单创建新目录，内部清单不入包
python scripts/make_submission.py WORKSPACE/submission.json --output WORKSPACE/final_submission --upload-only

# 已建立四层复审记录时，逐个传入实际交付文件，路径相对项目工作区
python scripts/paper_readiness.py WORKSPACE --deliverable final_submission/论文.pdf
```

参见[复审记录格式](references/paper-review-contract.md)和[打包清单示例](references/submission-package-guide.md)。未加 `--upload-only` 时目录和外层ZIP包含内部清单。

`make_submission.py` 支持为每个上传文件设置 `max_bytes`，核验 XLSX 的指定结果区域，并扫描常见用户绝对路径、微信标识、危险 ZIP 路径、符号链接和系统垃圾文件。静态检查通过仍不代表视觉版式、模型正确性或全部隐私信息已经人工确认。

## 项目结构

```
math-modeling-contest/
├── SKILL.md                    # 精简后的核心执行规则
├── agents/                     # Agent 配置
├── scripts/                    # 维护中的可执行工具与历史兼容脚本
│   ├── build_docx.py           # DOCX 生成器（LaTeX→OMML）
│   ├── final_vfy.py            # DOCX 结构、正文格式和题注顺序预检
│   ├── audit_data_semantics.py # 数据粒度、单位、时间和字段语义审计
│   ├── model_contract_check.py # 结果表约束合同检查
│   ├── audit_figures.py        # nature-figure 审计入口
│   ├── figure_evidence_check.py# 图、数据、图注和就近分析关联检查
│   ├── experiment_contract_check.py  # 运行网格和同条件配对统计
│   ├── paper_readiness.py     # 核对交付件与四层复审记录
│   ├── make_submission.py      # 哈希、结果区域、隐私和 ZIP 安全打包
│   ├── pipeline_manager.py     # 历史兼容材料，不作为当前执行入口
│   ├── quality_gate.py         # 历史启发式门禁，不用于证明终稿通过
│   └── ...
├── references/                 # 参考文档
│   ├── algorithm-library/      # 7 类算法库（优化/预测/评价/图论/统计/综合/ML）
│   ├── role-guides/            # 建模手/编程手/论文手角色指南
│   ├── problem-triage.md       # 六维选题评估
│   ├── integrity_gate_checklist.md  # 学术诚信 7 类检查
│   ├── model-formulation-guide.md   # 模型建立指南
│   ├── final-revision-workflow.md   # 工单修订、分页锚点和版本封版合同
│   ├── submission-package-guide.md  # 官方上传栏与提交包核验
│   └── ...
├── vendor/nature-skills/       # 本地集成的科研绘图工作流
└── templates/                  # 论文模板（LaTeX + DOCX）
```

维护原则：`SKILL.md` 只保留触发后必须执行的核心流程；长示例、算法细节、格式规范和审计清单放在 `references/`，避免主入口过长或重复。

## 维护验证

```bash
python -m unittest discover -s tests
```

local.12 在本机通过157项自动化测试和skill-creator结构校验。另用3份已有工作簿交叉核对42个结果区域，两种读取方法均统计到1887个数值单元格。旧稿静态检查覆盖66个公式、7幅图和20张表。上述检查没有重算比赛模型或逐页复审论文。主入口和可用脚本见[SKILL.md](SKILL.md)。

## 历史版本 v5.8.1+local.11

本地增强版吸收了多轮真实复审工单中反复暴露的问题，但没有把某一道赛题的金额、页码、文件名或模型结论写进通用规则。

| 工单阶段暴露的问题 | 已沉淀的通用能力 |
|---|---|
| 显示时间与真实物理区间错位 | 区分源表标签、数组槽位、物理区间和决策信息时点，并检查首尾与跨日边界 |
| 摘要和各问只有公式与结果 | 每问建立信息、变量、模型、推导、算法、执行、结果、验证和边界闭环 |
| 表号倒序、正文短页、跨页表叠行 | DOCX 题注顺序预检，加上短页、孤立标题、长表和分页锚点的渲染审查 |
| 支撑材料泄露本机路径或上传错外层包 | 支持文件隐私扫描、ZIP 安全检查、上传栏映射和单文件大小限制 |
| 中文图在其他系统重建成方框 | 要求探测真实安装字体、检查字形覆盖、缺字体失败并人工检查成品 |
| 无界面环境绘图崩溃 | Matplotlib 在导入 `pyplot` 前固定非交互式 `Agg` 后端 |
| XLSX/图形被错误宣称逐字节或逐像素一致 | 分开使用文件哈希、工作簿结构与数值容差、PDF 文本/分页锚点和视觉检查 |
| 自动报告显示 PASS 但未发现视觉问题 | 自动检查只定位风险，最终结论必须绑定当前渲染稿和真实人工查看 |

### 可执行增强

- `final_vfy.py --style-audit`：发现具有稳定邻近参照的正文直接格式异常。
- `final_vfy.py --caption-audit`：发现正文中图题或表题倒序、跳号、重号。
- `--fail-on-style-outliers`、`--fail-on-caption-order`：确认文档约定后，将对应警告提升为失败。
- `make_submission.py`：新增 `max_bytes`、支持文件隐私扫描、ZIP 路径穿越/符号链接/系统垃圾检查，并从发布清单中移除源文件路径。
- `final-revision-workflow.md`：新增官方要求优先、工单分类、基线冻结、分页锚点、准确的一致性表述、固定导出环境和上传件复核合同。

### local.11 历史验证

- 完整自动化测试：144 项通过。
- skill 结构校验通过。
- 真实旧稿回归：能识别修订前的表号倒序和正文格式异常，修订后版本对应警告归零。
- 真实旧支撑包回归：能定位审计 JSON 中遗留的 Windows 用户绝对路径。

旧 `pipeline_manager.py`、`gate_contracts.py` 和 `quality_gate.py` 仅保留兼容与历史参考，不是当前执行入口，也不能单独证明论文、模型或提交包已经通过最终审查。

## 许可证

MIT License。第三方模块遵循各自许可。
