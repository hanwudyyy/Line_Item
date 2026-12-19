# 开发与复现

[返回项目首页](../README.md) · [研究示例](walkthrough.md) · [G4 稳定性与性能优化执行计划](G4_稳定性与性能优化执行计划.md) · [G5 研究能力与可视化扩展计划](G5_研究能力与可视化扩展计划.md)

## 深入研究

客户端通过 `POST /api/v1/research/start` 提交问题和样本。默认先展示计划，确认或拒绝时带上当前修订号。自动模式在预算内继续研究。研究历史按会话保存，可从 `GET /api/v1/research/{run_id}/export.zip` 下载。

| 模块 | 职责 |
|---|---|
| [sources](../finance_lab/sources) · [samples.py](../finance_lab/samples.py) | 采集、缓存、字段出处和样本发现 |
| [semantics.py](../finance_lab/semantics.py) | 口语表达、财务维度、模板适用性和默认排序 |
| [research.py](../finance_lab/research.py) · [ops](../finance_lab/ops) | 拆解问题，校验和执行步骤，依据缺失、样本量及时间覆盖决定是否补充分析 |
| [conclusion.py](../finance_lab/conclusion.py) | 按结果编号核对事实，记录未通过核对的声明 |
| [research_store.py](../finance_lab/research_store.py) | 保存研究，打包研究记录、样本和清单，离线重算 |

完整研究 ZIP 包含 `research.json`、`report.md`、`data/panel.csv`、`data/panel.json` 和 `manifest.json`。来源授权未确认时，分享版和审计版仅提供 `missing_inputs.json` 与 `manifest.json`，核验返回 `missing_inputs`。复算入口会识别包类型，无需调用模型。分享前检查研究问题和完整样本。复算通过仅表明记录与包内数据一致。

## 快速回答的数据流

```mermaid
flowchart TD
    A["网页提问"] --> B{"解析方式"}
    B --> C["本地规则"]
    B --> D["模型候选方案"]
    C --> E{"方案校验"}
    D --> E
    E -->|需要补充| A
    E -->|可执行| F["用户确认"]
    F --> G["任务计算与成员明细"]
    G --> H["主结果"]
    H --> I["必跑检查与可选模型探索"]
    H --> J["证据核验与报告"]
    I --> J
    J --> K["导出 ZIP"]
    K --> L["从原始样本离线复算"]
```

| 位置 | 用途 |
|---|---|
| [frontend/src](../frontend/src) · [api.py](../finance_lab/api.py) | React 工作台、会话、模型设置、解析与确认接口 |
| [intent.py](../finance_lab/intent.py) · [intent_model.py](../finance_lab/intent_model.py) | 规则和模型两条解析路径、追问、默认值、澄清 |
| [study_service.py](../finance_lab/study_service.py) · [服务契约](study_service_v1/README.md) | 研究状态和确认流程，历史版契约示例 |
| [tasks](../finance_lab/tasks) · [统计口径](q3c_statistical_spec.md) | 五类任务、杜邦分解、分组统计 |
| [compat](../finance_lab/compat) | 旧任务执行器与旧季度操作，只用于复算历史研究和等价核对，新功能不要引用 |
| [agent.py](../finance_lab/agent.py) · [mandatory_checks.py](../finance_lab/mandatory_checks.py) | 探索预算、工具调用、必跑检查 |
| [report.py](../finance_lab/report.py) · [replay.py](../finance_lab/replay.py) | 声明核验、报告生成、复算差异定位 |

## 本地开发

安装步骤见 [README](../README.md#本机运行)。先运行 `make api`，再开一个终端运行 `make web-dev`。Vite 的 5173 端口把 API 请求转发至本机 8000 端口。后端本地接口说明在 [Swagger UI](http://127.0.0.1:8000/docs)。

默认数据库位于 `data/processed/finance_lab.duckdb`。例如，使用 `FINANCE_LAB_DB=/tmp/finance-lab-trial.duckdb make api` 可单独试用。不同浏览器会话的研究记录相互隔离。请保留已有数据库，使用新的路径即可重新开始。

## 模型配置

可直接使用网页“模型设置”，或在仓库根目录执行 `cp -n .env.example .env` 并填写本机配置。进程环境变量优先于同名文件配置。自定义配置只覆盖当前会话，保存后用于后续模型解析和研究助手探索。恢复环境变量并保存可清除当前覆盖项。

基础地址可含服务商指定的版本前缀。项目使用 Chat Completions 接口。连接测试要求收到布尔值为真的 JSON 对象 `{"ok":true}`，模型是否理解财务口径仍需单独评测。服务进程未实现闲置会话密钥的定时清理。建议单用户本机使用，勿把服务端口直接暴露到公网。

## 联网取数

随仓库提供的样本可直接使用。每份新面板保存在 `samples/<市场>/` 的独立子目录，`provenance.json` 用于追溯数据来源。导入和删除会修改本机样本目录。提交前检查自选组合与新增文件，清理缓存前先确认是否还需要离线重建。

- **美股**　在「数据集管理 → 美股 → SEC 联系方式」中填写英文名称和有效联系邮箱（保存在本机 `data/settings/sec_contact.json`，不进 git）；也可以沿用根目录 `.env` 中的 `SEC_USER_AGENT`，界面填写的优先。在「数据集管理」中按 SIC 选择行业。设置进程环境变量 `FINANCE_LAB_EDGAR_OFFLINE=1` 可限制为只读缓存。
- **A 股**　可按行业导入，也可填写组合名称和股票代码。数据由 API 进程通过 AKShare 读取东方财富年报，`akshare` 已列入 `requirements.lock.txt`，旧环境需重新运行 `make setup`。网页新导入的行业样本（`cn_csrc_*`）不进 git。设置 `FINANCE_LAB_CN_OFFLINE=1` 可限制为只读缓存。
- **日本**　在「数据集管理 → 日本」填写 EDINET 密钥（保存在本机 `data/settings/source_keys.json`，不进 git），或在 `.env` 填写 `EDINET_API_KEY`，界面填写的优先。按东证 33 业种导入，金融类四个业种暂不支持。首次导入会下载约 600 MB 的书类一览，各行业共用。
- **韩国**　在「数据集管理 → 韩国」填写 OpenDART 密钥，或在 `.env` 填写 `OPENDART_API_KEY`。按 KSIC 行业导入。接口速度波动较大。日本、韩国样本的转发授权未核实，只保存在本机，不进 git。

四个市场共用一个后台任务，一次只导入一个，可以取消；下载过的部分保留在本机，再次导入会接着用。导入失败或取消时原样本不变。网页只导入年报，季度数据用 `scripts/build_*_periods.py` 构建。行业目录与选样规则在 `finance_lab/sources/{cn,jp,kr}/industry.py`。

## 季度数据与版本管理

年度、单季、累计和滚动四季共用期间参数。模型提出分析步骤，程序校验期间和指标，随后使用冻结快照运行。模型服务故障时提示重试。未配置模型时使用规则解析。

| 数据 | 如何使用 |
|---|---|
| 美股汽车 | 仓库内的 `samples/quarterly/us_sic3711.json` 绑定年度样本 |
| A 股汽车 | 仓库内的 `samples/periods/cn_1858ffc4/current.json` 指向已发布版本 |
| C15 季度 | 可选本机入口 `c15_periods`。原文、抽取文本和发布文件均不随 Git 分发 |

具备对应本地资料时，按[公告定位表](c15_annual_locators.json)将匹配的 PDF 与文本放在 `data/raw/d2_annual_reports/`，文件名形如 `600519_2024.pdf`、`600519_2024.txt`。文件哈希不匹配时停止导入。无参数命令只生成候选版本，核对输出目录内的 `gaps.json` 和 `reconciliation.json` 后，再用第二条命令启用。

```bash
.isolated/bin/python -m finance_lab.sources.cn.originals
.isolated/bin/python -m finance_lab.sources.cn.originals --activate
```

以下演练使用临时目录，模拟上半年收入修订，比较受影响的单季、滚动窗口、名次和结论，再恢复旧指向。可对照[预期变更清单](b6_release_drill.json)。已保存研究始终读取原快照，查看新版本请新建研究。

```bash
.isolated/bin/python scripts/period_release_drill.py
.isolated/bin/python -m pytest -q tests/test_g2_13_release.py tests/test_g2_13_b5_b6.py tests/test_g2_13_period_contract.py
```

只有本地年报核验用例依赖未分发的 C15 原文。在线更新和当前覆盖缺口见[实施记录](G2-13B_首批实施与数据核验.md)。

## 回归与数据

```bash
make test          # 完整离线组：全库，含跨版本固定样例与篡改检测
make test-daily    # 日常离线组：核心链路（确认/计算/季度/权限/恢复/导出/取消/复算），本机约 100 秒
make web-build
# 可选联网组（向配置的服务发送数据并可能产生费用，先核实数据使用范围）
make test-online
# 仅检查 G1 模块时可单独运行下一行
.isolated/bin/python -m pytest -q tests/test_g1_*.py
.isolated/bin/python scripts/eval_intent_model.py --suite all --mode rule --out reports/rule.json
.isolated/bin/python -m finance_lab.replay docs/examples/peer-comparison.zip
```

G4-5：`tests/g3_baseline.environment` 以预导入 C15 的模板库为起点（共享只读样本，样本哈希或规则版本变化自动重建），每个用例复制模板得到独立临时库，写入互不影响；重复执行同一测试成本从约 4 秒冷导入降到文件复制。慢例排查用 `make test -- --durations=30` 或 `pytest --durations=30`。

### G4 诊断与性能基线

- 诊断默认关闭。`FINANCE_LAB_DIAG=1 make api` 开启后，请求、样本加载、模型调用、导出等事件写入 `data/diagnostics/g4.jsonl`（8 MB × 4 轮转，`FINANCE_LAB_DIAG_DIR` 可改目录）。日志只含白名单字段，不记密钥、完整问题与模型原文，不参与结果编号与导出内容。
- 性能基线：`PYTHONPATH=. .isolated/bin/python scripts/benchmark_g4.py --warmup 3 --runs 30`，原始结果写 `reports/g4/`。场景与首轮数据见 [G4-0 基线测量报告](G4-0_基线测量报告.md)。
- 预热策略：`FINANCE_LAB_WARMUP=recent|current|all`（默认 recent：默认样本 + 最近使用至多 2 个）。对照实验：`PYTHONPATH=. .isolated/bin/python scripts/g4_warmup_experiment.py --runs 5`，结果见 [G4-2 预热策略对照实验](G4-2_预热策略对照实验.md)。
- 历史清点（停写副本、只读）：`PYTHONPATH=. .isolated/bin/python scripts/audit_records_g4.py <数据库副本> --out reports/g4/records_audit.json`，判定每条记录的查看、复算、续研能力，见 [G4-1 记录](G4-1_历史清点与中断复现.md)。

常规回归使用本地样本和模拟模型。线上评测需显式改为 `--mode model`，会向配置的服务发送数据并可能产生费用。请先核实数据使用范围。

- [C15](../samples/c15_2021_2024) 为排名演示面板，按 2024 年末行业划分，使用 2021–2024 年合并报表。选择与抽核过程见[数据说明](d2_3_release_report.md)。原始取数缓存和年报 PDF 未随仓库发布。
- [两家公司样本](../samples/annual_reports) 用于历史兼容。模拟企业见 [demo.csv](../tests/fixtures/demo.csv)。使用自备数据时按 [demo.json](../tests/fixtures/demo.json) 声明口径，代码按文本保存，财务数值使用统一单位，缺失留空。
- 旧版 Streamlit 页面已在 G3-7 移除，网页入口统一为 `make api`。自备 CSV 用命令行试算，示例为 `.isolated/bin/python -m finance_lab.import_csv tests/fixtures/demo.csv tests/fixtures/demo.json 2023 制造业`。
- 可选取数环境通过 `make setup-source` 单独安装。两套环境都安装后可运行 `make check`。仅在需要联网取数时使用 `make probe`，不要将本地取数目录或个人研究结果加入提交。

## 写作对照评测

`tests/fixtures/g2_13_writing/` 存放 24 道开发题（`cases.json`）和改写前的冻结结果（`frozen/`，代码 `6998019`）。用它比较新旧版本的结论写法。正式盲评题另行隔离，不放进仓库。

```bash
# 1. 用当前代码按题运行。每题在新研究里提问，同一份代码跑两次，看模型波动。会调用 .env 里配置的模型
PYTHONPATH=. .isolated/bin/python scripts/g2_13_freeze_writing.py --out reports/eval_<提交号> --runs 2 --label <提交号>
# 2. 生成盲读答卷：随机分配 A/B，密钥只给组织者
.isolated/bin/python scripts/g2_13_blind_pack.py pack --new reports/eval_<提交号>/run1 --out reports/blind_<提交号>
# 3. 读者交回评分表后汇总解盲
.isolated/bin/python scripts/g2_13_blind_pack.py score --key reports/blind_<提交号>/_密钥_仅组织者.json --sheets 读者1.csv 读者2.csv --out reports/盲读结果.md
```

- 第 1 步约需 20–40 分钟，`--no-model` 只跑内置规则、不产生费用，`--only W05,W09` 只跑指定题。快速回答的页面文字由前端组件渲染，需要 node。
- 两次运行的结论都要看。只在一次运行中出现的退步，多半是模型规划的随机差异，不算版本差异。
- 答卷只含问题和读者看到的文字，不含版本、编号或哈希。组员操作说明见小组作业目录下的 `测试报告/G2-13_盲读说明.md`。
