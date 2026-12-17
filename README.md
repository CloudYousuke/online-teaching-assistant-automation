# Online Teaching Assistant Automation

**线上助教自动化 · 从一张数学作业图到一份可核对的日报**

家长把同一张作业发了两次，后来又发了订正。晚上汇总时，这算几个人、几分？如果发日报时掉线，怎么知道该补哪几件？

这里把一份线上数学助教工作的做法拆成了能在本地运行的小项目。用虚构作业练习收件、批改、记分、制表和查回执。想先看这份工作平时在做什么，可以直接读[给新手的第一课](docs/给新手的第一课.md)。

**Python 3.10+ · Windows / macOS / Linux 安装步骤 · 无需模型密钥 · 示例安装后可断网运行**

![三名虚构学生的演示日报，初一和初三各一人得一分，初二一人得零分](assets/sample.png)

## 复制给你的 Agent

```text
请在 GitHub 找到 Online Teaching Assistant Automation（online-teaching-assistant-automation）。
核对仓库标题、中文说明和 mathcheck 模块。有重名时请我提供链接。
阅读 README.md 和 AGENTS.md，检查代码和依赖，在独立 Python 环境完成本地部署。
先跑 doctor、全部测试、demo 和 week，打开一张批改图和 Excel 验证结果。
再用 practice 生成一组没有复核记录的虚构来件。若你能看图，请逐张查看原卷、
核对卷面日和答案，按 docs/数据与批改.md 填写工作区内的 reviews.json，再运行 prepare。
不要从 demo 复制结论。给我看图片、成绩、异常、模拟回执和还需要人工完成的步骤。
只用虚构数据，不连接聊天软件、不上传材料、不改现有任务、不发真实消息。
```

## 自己动手

下载 ZIP 解压或克隆仓库，进入有 `requirements.txt` 的目录。推荐 Python 3.12。以下命令里的 `../ta-demo` 必须是**尚不存在**的目录，示例不会覆盖已有数据。

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
& $py -m mathcheck doctor
& $py -m unittest discover -s tests
& $py -m mathcheck demo --root ../ta-demo
& $py -m mathcheck week --root ../ta-demo --monday 2025-04-07
```

**macOS / Linux**

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m mathcheck doctor
python -m unittest discover -s tests
python -m mathcheck demo --root ../ta-demo
python -m mathcheck week --root ../ta-demo --monday 2025-04-07
```

Windows 没有 `py` 时，用 `python --version` 确认版本，改用 `python -m venv .venv`。后文的 `python` 在 PowerShell 中对应 `& $py`。安装、字体和故障定位见[环境手册](docs/安装与环境.md)。

## 跑完打开什么

打开 `../ta-demo/runs/2025-04-08/`。本轮有 9 条虚构来件。5 张图进入批改，还有一次重复、一条提问、一张跨周卷和一张恰好在 22:01 到达的晚交图。

| 想看什么 | 打开哪个文件 | 核对结果 |
|---|---|---|
| 原卷和批改图 | 工作区 `original/` 与本轮 `corrected/*/marked.png` | 5 张批改图，原卷不变，错题和订正分别保留 |
| 谁交了、哪天得分 | `scores.json`、`changes.json` | 4 条学生日记录。周二 3 人，2 人得 1 分、1 人得 0 分。另有周一 1 人 |
| 每张图最后去哪了 | `audit.json` | `actions` 逐条给出去向，`questions` 单列家长问题 |
| 该给谁看什么 | `daily-g*.png`、`biweekly-g*.png`、`assistant-*.png` 和 `assistant-*.xlsx` | 年级图用化名，内部表保留虚构姓名，0 分和空白分开 |
| 投递能否恢复 | `plan.json` 与工作区 `outbox/` | 小群模拟 5 图 4 文，日报模拟 9 件。两阶段分别 9/9 |

`demo` 自带按虚构算式预填的判卷结果，自动演示两阶段确认。**它不会验证 AI 的识图水平。** 想让 Agent 真正看图，另开练习目录。

```sh
python -m mathcheck practice --root ../ta-practice
```

这时应有 7 条待复核记录。请参照[数据与批改](docs/数据与批改.md)核对真实可见的答案，填入练习目录的 `reviews.json`。练习图为印刷体。手写识别能力要用另行获准的样本测试。

```sh
python -m mathcheck prepare --root ../ta-practice --day 2025-04-08
```

## 工作流与边界

```mermaid
flowchart TD
    I[本地来件与上轮晚交] --> T{根据原消息时间分轮}
    T -->|截止后| N[留到下一轮]
    T -->|本轮| R[核对会话、学生、卷面日和版本]
    R -->|有疑点| H[交人工确认]
    H --> R
    R --> Q[对照当周题库逐题复核]
    Q --> S[合并订正并计算日分]
    S --> P[红笔批注、导出 Excel 并逐格回读]
    P --> V[审核反馈清单]
    V --> F[模拟小群反馈并核回]
    F --> D[单独确认日报版本]
    D --> O[模拟九件日报并核回]
```

- 计分依据是学生编号和卷面日。全对或订正全对得 1 分，0 分也计参与。没有连续奖励。提交时间决定处理轮次和可用题库周。
- 本地程序能检查消息与身份映射、题库结构与版本、题号覆盖、重复与订正，自动绘图、制表、分阶段模拟投递。**它无法发现未导入的消息。** 看图、定数学正误、核实身份和判定争议仍需人或获准的多模态 Agent。
- 公开版只读写本地文件。未附真实题卷、名单、内部程序、微信凭据、自动登录、桌面控制、定时任务和云端模型。模拟回执仅证明本地收件箱能读回。真实平台接入须按本机权限独立验收。
- 不要上传私人工作区、学生作业、聊天截图或数据库。仅使用已获授权的材料。在公开 issue 里请使用虚构样例复现。

## 想继续搭建

| 文档 | 能解决什么问题 |
|---|---|
| [给新手的第一课](docs/给新手的第一课.md) | 哪类线上助教工作适合自动化，如何估算真实工作量 |
| [实战复盘](docs/实战复盘.md) | 第一版踩过的坑、实际收件节奏、缩略图、掉线、计时和模型用量 |
| [环境手册](docs/安装与环境.md) | 解释器、字体、账号、存储、任务接续和故障排查 |
| [数据与批改](docs/数据与批改.md) | 从一张图创建第一条复核，理解输入格式和判分边界 |
| [投递与恢复](docs/投递与恢复.md) | 模拟中断、逐件查证、版本变更和安全重试 |
| [微信接入与验收](docs/微信接入与验收.md) | 安全选择本地接口，按隔离测试、只读对照、人工放行的顺序验收 |
| [Agent 执行说明](AGENTS.md) | 让你的 Agent 完成安装、看图练习和本机验收 |
