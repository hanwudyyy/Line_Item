# 财报研究助手 · 0.1 开发基线

从 [执行计划](执行计划.md) 开始。网页支持六家模拟公司的回归测试，也能用贵州茅台和山西汾酒 2022–2024 年的合并报表做离线分组。公开年报样本用于核对计算与字段，网页目前由用户手动调整门槛。

## 运行

在此目录打开终端。当前 Mac 已配置好两个独立虚拟环境，直接执行下列命令。

```bash
make check
make test
make demo
make app
```

网页仅监听 [本机 8513 端口](http://127.0.0.1:8513)，已启动时直接打开，按 Control+C 可停止前台进程。在模拟样本中，门槛由 10 改为 5 时，“换组企业”从丙变成无。切换到公开年报样本后，门槛 10 下两组各有一家，改为 170 后观察组为空。展开原始数据即可查看年报出处。点击下载保存参数和结果。需要复算时，将该文件路径传给下列命令。

```bash
.isolated/bin/python -m finance_lab.replay reports/bd5fbc9266b3ae57.json
```

## 网页工作台（React + FastAPI）

需要 Node.js 20 以上。第一次运行先安装前端依赖并构建，之后启动后端即可，后端会同时提供页面和接口。

```bash
make setup
make web-install
make web-build
make api
```

打开 [本机 8000 端口](http://127.0.0.1:8000)。首次启动要把数据集导入本地数据库，第一次打开页面需要等 10–20 秒。修改前端代码时另开一个终端运行 make web-dev，在 5173 端口热更新，接口自动转发到 8000。环境变量 FINANCE_LAB_DB 可以把数据库指到别处，便于试用时不影响默认库。

一次研究分五步：提问、核对方案、看结果、稳健性检查、导出。页面把系统替你补上的默认设置标成黄色，确认后才计算。追问时只说要改的地方；换一类分析请切到“问一个新问题”，之前的研究会保留在左侧“历史研究”中。模型解析需要在 .env 中配置 LLM_BASE_URL、LLM_API_KEY 和 LLM_MODEL，未配置时页面只提供规则解析。

## 在新电脑上复现

已验证 macOS arm64、Python 3.14.7。解压后进入 finance-lab 并运行 make setup，再运行 make test。需要联网探测时另运行 make setup-source。锁文件记录了本机的依赖版本，其他平台未验证。无 Make 时按 Makefile 中的 Python 命令执行。不要复制虚拟环境。

- .isolated 只负责网页、计算和测试。requirements.lock.txt 固定依赖。测试走内存 DuckDB，不访问行情接口、不需要账号或密钥。
- .source 单独安装 AKShare。make probe 按 2023、2022、2024 年末检查两张表，失败即停，覆盖 reports/probe.json，仅保存列名和数量。单表需翻多页，避免频繁执行。另用 .source/bin/python scripts/check_profit.py 核对一家企业的利润字段。
- tests/fixtures/demo.csv 是测试模板，金额单位为万元，全部虚构。samples/annual_reports 存放从四份公开年报摘取的两家公司共六行数据和出处。大批量原始数据放 data/raw，清洗结果放 data/processed。执行记录放 reports。请勿向仓库提交密钥、原始财务数据或试用者身份信息。
- finance_lab/core.py 负责校验、对齐、计算及复算。schema.py 是面向东方财富字段的口径检查，命令行导入时按元数据类型调用。scripts 只作独立探测。docs 记录测试结果。

当前隔离指两个 Python 依赖环境，不提供操作系统级安全隔离。运行期模型权限须在后续单独实现。复算命令按哈希查找样例，导入数据下载的结果需要用 --csv 指定原始文件。

## 换一份数据做离线检查

按 tests/fixtures/demo.csv 与 demo.json 的列名和元数据制作副本。财务值用同一单位的普通数字，不填百分号、千位逗号或 NA，缺失留空。代码按文本存储。命令行可运行下列例子。

```bash
.isolated/bin/python -m finance_lab.import_csv tests/fixtures/demo.csv tests/fixtures/demo.json 2023 制造业
```

该命令输出两个条件的结果，写入文件前可自行检查。真实来源说明应另附逐条公告和核对记录。导入时用 JSON 声明数据来源和字段口径，实际值由提交数据的人对照报表。网页选择“导入 CSV 与口径说明”即可选择文件、基准年和行业。

## 最短验收路径

Mac 上也可以在已配置的工作区双击 scripts/启动演示.command。首次在其他机器上使用时按上面的步骤建立环境。若系统解压工具显示中文文件名乱码，改用 Python 3 的 zipfile 模块解压。后续下载结果文件应沿用当前版本的计算规则复算。

首次测试建议先读 docs/验证记录.md，再按 docs/首轮验收.md 设计新问题。已有探测摘要在 docs 里留档，新一次联网探测只写 reports。不要将接口返回行数直接视为有效制造业样本数。

公开年报样本可通过 `.source/bin/python scripts/check_annual_sample.py` 与 AKShare 单家公司年报接口交叉核对。该脚本需要联网，结果写入 reports/annual_crosscheck.json。
