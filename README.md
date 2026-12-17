# 本地离线智能问答机器人 · 意图识别 + RAG 检索

一个完全跑在本地的问答机器人：用户说一句自然语言，系统判断他是在**问知识**还是在**找页面**，
然后给出带出处的条款原文、或引导他跳到对应功能页。

不依赖云服务、不调用闭源 API。大模型在本机 CPU 上跑，`git clone` 之后装个环境就能跑起来。

> **关于数据**
> 这个仓库的业务场景为一个虚构的**图书馆**（24 个功能页 / 5 份规章 / 27 条条款），
> 换领域只需要改 `data/` 目录，不改代码 。

<p align="center">
  <img src="docs/media/03-qa-then-jump.webp" width="86%" alt="问「借期是多久」→ 命中条款原文 → 确认后跳转到续借申请页">
</p>

<p align="center"><sub>问「借期是多久」：先给带出处的条款原文，再问要不要跳转过去</sub></p>

---

## 快速开始

需要两样东西：**Python 3.9+**（实测 3.11）和**本机 Ollama**（跑意图识别模型，约 1 GB）。

```powershell
git clone <repo>
cd intent-rag-demo

# 1. 建虚拟环境
python -m venv .venv
.venv\Scripts\Activate.ps1          # Windows PowerShell
# source .venv/bin/activate         # macOS / Linux

# 2. 装 Python 依赖：4 个纯 Python 包 + requests，都有 wheel，不编译
pip install -r requirements.txt

# 3. 装 Ollama（见下方「安装 Ollama」），然后拉模型
ollama pull qwen2.5:1.5b-instruct

# 4. 跑
python cli.py -q "我要预约"           # 单次提问
python cli.py                        # 交互式对话
python tests/smoke.py                # 20 条用例
```

跑通会看到这样的输出（第 4 步里第一条命令）：

```
[需要澄清] 【导航】匹配到多个页面，请回复：第一个 / 第二个
1. 图书预约
2. 座位预约
3. 研讨间预约
```

> PowerShell 5.1 不支持 `&&` 串联命令，`git clone` 和 `cd` 请分两行写（或用 `;`）。
> 若报「因为在此系统上禁止运行脚本」，先执行
> `Set-ExecutionPolicy -Scope Process Bypass`（只影响当前窗口）。
> 不想激活也可以直接用 `.venv\Scripts\python.exe cli.py`。

不需要 GPU，不需要向量库，不需要联网（模型下载完之后）。全部推理都在本机 CPU 上跑。

想要更准的口语召回，还可以再叠一层向量检索（见 [能力分级](#能力分级) 的 L1）。

## 演示

十段录屏，覆盖全部 8 个响应码。动图是压缩过的（原 127 MB → 8 MB），长答案有删节。

### 答完能接着问，答不了就说答不了

<p align="center"><img src="docs/media/04-cancel-then-ask.webp" width="76%" alt="回复「取消」后继续追问研究生借阅额度"></p>
<p align="center"><sub>取消上一条的跳转，接着问「研究生借阅额度是多少」，按新问题重新走一遍链路</sub></p>

会话里保留了最近 3 轮，但待确认状态只会被「确认 / 取消 / 超时」消费掉。
取消之后不存在残留，不存在「上一条没说清就卡住」。

<p align="center"><img src="docs/media/10-guardrails.webp" width="76%" alt="越权页面拒接、业务外问题拒答"></p>
<p align="center"><sub>上半段：读者身份访问编目加工，明确拒接；下半段：天气、护照这类业务外问题，直接说未收录</sub></p>

知识库里没有护照业务，它不会拿「办证」的条款糊弄你。这是这套检索门控最想证明的能力。

### 导航：一句口语换到一个页面

<table>
<tr>
<td width="50%"><img src="docs/media/05-nav-seat.webp" alt="「打开自习座位」被识别为座位预约，先弹确认"><br><sub>「打开自习座位」→ 识别为「座位预约」，先弹确认</sub></td>
<td width="50%"><img src="docs/media/06-nav-alias.webp" alt="回复确认后真正跳转，紧接着问我要预约进入歧义"><br><sub>回复「确认」→ 真正跳转；紧接着问「我要预约」→ 进入歧义</sub></td>
</tr>
</table>

「自习座位」这四个字本身不等于任何页面名，它是 `data/intent.json` 里 `NAV_SPACE_SEAT`（座位预约）
登记的别名之一。这一层是纯字面召回，模型不可用也能命中。

### 组级说法 → 反问，而不是瞎猜

「我要预约」同时命中图书预约 / 座位预约 / 研讨间预约，系统不猜，列出来让用户选：

<table>
<tr>
<td width="50%"><img src="docs/media/07-ambiguity-pick.webp" alt="选第三个 → 研讨间预约 → 确认跳转"><br><sub>选第三个 → 研讨间预约 → 确认跳转</sub></td>
<td width="50%"><img src="docs/media/08-ambiguity-retry.webp" alt="回一句「嗯」不算有效选择，重新列出选项后取消"><br><sub>回一句「嗯」不算有效选择，重新列出选项后取消</sub></td>
</tr>
</table>

### 权限：同一句话，换个身份

"角色" 是请求参数，不是提示词里的设定。权限判断在导航命中之后、跳转执行之前，
确认那一刻还会再校验一次（防止确认期间角色被改）。

<p align="center"><img src="docs/media/09-role-switch.webp" width="86%" alt="`role 馆员` 切身份后，同一句「打开编目加工」从无权限变成待确认跳转"></p>
<p align="center"><sub>`role 馆员` 切身份后，同一句「打开编目加工」从无权限变成待确认跳转</sub></p>

### 环境就绪的样子

换台机器也能复现：建 venv、装依赖、拉模型、`python cli.py`，全程不超过十分钟。

<table>
<tr>
<td width="50%"><img src="docs/media/02-setup-and-run.webp" alt="建好 venv、激活、启动交互模式"><br><sub>建 venv → 激活 → 进交互模式</sub></td>
<td width="50%"><img src="docs/media/01-ollama-check.webp" alt="ollama list 确认意图识别模型就绪"><br><sub>`ollama list` 确认意图识别模型就绪</sub></td>
</tr>
</table>

具体命令见上面的 [快速开始](#快速开始) 和 [安装 Ollama](#安装-ollama)。

<details>
<summary>展开：上面这些场景的纯文本输出</summary>

```
你：借期是多久
[待确认跳转] 【问答】普通图书借期 30 天；新书借期 14 天，到期不得续借；工具书、年鉴、
期刊合订本仅限馆内阅览，不外借。每册图书可续借 2 次，每次延长 30 天……
（依据：DOC01-12《借阅与续借规则》借阅与续借规则 > 1.2 借阅期限与续借）
【确认】是否要跳转到【续借申请】页面查看？
（300 秒内回复“确认”执行跳转，回复“取消”则不跳转）
  目标页面：续借申请（borrow_renew）

你：我要预约
[需要澄清] 【导航】匹配到多个页面，请回复：第一个 / 第二个
1. 图书预约
2. 座位预约
3. 研讨间预约

（选项顺序取决于模型这一轮的输出，不保证稳定）

你：查询
[需要澄清] 【问答】读者可在个人中心查询本人借阅历史，历史记录保留 3 年……
【导航】匹配到多个页面，请回复：第一个 / 第二个
1. 馆藏检索
2. 个人信息
3. 信用分查询
4. 借阅记录与证明

你：打开编目加工        （角色：读者）
[无权限] 【导航】您没有【编目加工】页面的访问权限，请联系管理员开通

你：打开编目加工        （角色：馆员）
[待确认跳转] 【确认】识别到您想要跳转至【编目加工】页面，是否确认跳转？

你：办护照要多久
[未识别] 【问答】未在规章文档中检索到相关条款，建议咨询服务台确认。
```

</details>

> 录屏用的脚本与预期输出见 [`docs/demo_script.md`](docs/demo_script.md)，那是 12 幕的完整录制手册，
> 含每个响应码的触发方式。

---

## 安装 Ollama

意图识别用 `qwen2.5:1.5b-instruct`（986 MB）在本机跑，不用 GPU，一句话约 1–3 秒。

### 1. 装本体

到 [ollama.com/download](https://ollama.com/download) 下载 Windows 安装包（`OllamaSetup.exe`），双击装完即可。

安装程序会把它注册成登录自启的后台服务。

验证：

```powershell
ollama list
```

能列出表头（哪怕模型列表为空）就说明服务起来了。

### 2. 拉模型

```powershell
ollama pull qwen2.5:1.5b-instruct
```

首次拉取约 1 GB，看网速，通常几分钟。完了再 `ollama list` 应该能看到：

```
NAME                     ID              SIZE      MODIFIED
qwen2.5:1.5b-instruct    65ec06548149    986 MB    3 days ago
```

### 3. 验证接口

```powershell
curl.exe http://127.0.0.1:11434/api/tags
```

> 必须写 `curl.exe`。PowerShell 里 `curl` 是 `Invoke-WebRequest` 的别名，直接写会报参数错误。

返回含 `qwen2.5:1.5b-instruct` 的 JSON 就通了。最后确认真接上了：

```powershell
python cli.py -q "打开研讨间预约"
```

输出里有 `意图：NAV_SPACE_ROOM` 这一行，说明模型这层在工作。

### 4. 配置在哪

`config/local.yaml` 开头两行：

```yaml
ollama:
  host: "http://127.0.0.1:11434"
  model_name: "qwen2.5:1.5b-instruct"
```

换模型只改 `model_name`，代码不用动。内存够的话可以换 `qwen2.5:7b-instruct`，
对「办读者证」和「补办读者证」这类近似说法的区分会明显更好（见 [已知不足](#已知不足) 第 2 条）。

### 5. 模型不可用时会发生什么

适配器捕获连接异常后返回空候选，链路不会崩，自动退回别名表召回。
这时「打开研讨间预约」「我要预约」「借期是多久」这类说法仍然正常，只是更自由的口语会识别不到。
这是刻意留的兜底 —— 线上模型服务抖动时，导航功能不能跟着挂。

### 6. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `ollama serve` 报 `bind: Only one usage of each socket address` | 服务已在后台运行 | 正常现象，跳过即可，直接 `ollama list` 验证 |
| 提问要等 60 秒才返回 | 首轮加载模型，或机器太慢撞上超时 | 首轮慢正常，之后走缓存；持续慢就换更小模型 |
| 提问立刻返回但识别不到意图 | 服务连不上，或模型没拉 | `ollama list` 确认模型在；`curl.exe` 确认端口通 |
| 换了模型名不生效 | 改到了别的文件 | 只认 `config/local.yaml` 的 `ollama.model_name` |

---

## 架构

一次请求的完整链路：

```
用户输入
  │
  ├─ 文本归一化 ──── 去符号 / 实体同义词替换（data/entity.json）
  │
  ├─ 会话状态检查 ── 有待确认跳转？有歧义待选择？→ 走对应分支
  │
  ├─ 意图识别 ────── 模型候选 → 置信度过滤 → 疑问句抑制 → 字面锚定
  │                  → 别名补召回 → 上位词补全 → 同组收敛
  │
  ├─ 歧义与权限 ──── 组内多候选 = 反问；单一候选则校验页面权限
  │
  └─ 知识检索 ────── BM25(+向量) 并集 → 角色过滤 → 混合打分
                     → 三票门控 → 相对分截断 → 抽取式拼接
                          │
              ┌───────────┴───────────┐
        有导航目标                 只有知识
        先确认再跳                直接答 + 附带可跳页面
```

### 目录

```
api/main.py          FastAPI 接口，整条链路的编排（唯一入口）
business/
  text_preprocess.py   文本归一：实体表最长匹配替换
  nlu_service.py       意图识别 6 道后处理（本项目最核心的一块）
  route_check.py       歧义判定 + 页面权限校验
  rag_service.py       混合检索 + 门控 + 抽取式作答
  lexical_index.py     BM25 + 查询词覆盖率 + 条款命中率
  chunk_text.py        切块的检索表示（标题+章节+关键词+正文）
  confirm_service.py   跳转二次确认的状态机
  session_store.py     内存会话，保留最近 3 轮
  response_builder.py  统一响应体（code / need_jump / need_confirm / …）
adapter/
  local_adapter.py     调本机 Ollama 做意图识别
  embedding_adapter.py 调 sentence-transformers 做向量编码（可选）
data/                  全部业务知识与配置，换领域只改这里
tools/
  build_chunks.py      从 markdown 重建检索语料
  explain.py           打印一句话的完整处理链路
tests/smoke.py         20 条端到端用例
docs/demo_script.md    演示视频录制手册（12 幕 + 全部 8 个响应码）
```

---

## 几个关键设计

### 1. 为什么意图识别要加 6 道后处理

直接拿小模型（qwen2.5:1.5b）的输出用，线上会立刻翻车。实测踩到的三类问题：

| 问题 | 现象 | 解法 |
|---|---|---|
| 自信幻觉 | 问「办护照要多久」，模型给「挂失与补办」0.95 | **字面锚定**：候选意图必须能在用户原话里找到 ≥3 字的字面依据，找不到就丢 |
| 跨组乱塞 | 问「续借怎么弄」，附带输出「逾期处理」 | **同组收敛**：只保留 `conflict_group` 一致的候选 |
| 问句当导航 | 问「逾期处理怎么用」被当成要跳页面 | **疑问句抑制**：句首无「打开/进入」且带「怎么/如何/是什么」时不触发导航 |

还有两处不靠模型、靠词表的兜底：

- **别名补召回**：模型一个候选都没给时，按 `intent.json` 的别名表做字面匹配。这一层保证了「模型不可用」时导航还能用。
- **上位词补全**：用户只说「预约」这种组级说法时，补齐同组全部候选 → 触发反问，而不是让模型猜一个。

### 2. 为什么答案用「抽取式」而不是让大模型复述

规章条款是要担责任的文本。让模型改写「逾期费每天 0.1 元」这种句子，它有概率写成「0.5 元」，
而这种错误在问答场景里比「不知道」严重得多。

所以作答链路是：检索命中 → **原句照搬拼接** → 末尾附条款编号。
零改写、零幻觉、可追溯。需要口语化表达时，再在外面叠一层润色，那是另一层的事。

### 3. 三票门控：怎么判断「答不了」

检索系统最糟糕的行为不是答错，而是把不相干的条款硬塞给用户。这里用三个独立信号投票，任一达标即放行：

| 票 | 含义 | 阈值 |
|---|---|---|
| 语料覆盖率 | 查询实词按 IDF 加权后，有多少在本语料里出现过 | 0.50 |
| 语义相似度 | 向量 top1 的余弦相似度（无向量时此票恒 0） | 0.62 |
| 条款命中率 | 查询实词在命中条款正文里的占比 | 0.25 |

设计意图是「宁可多答一段，也不要把能答的拒掉」，所以是**或**关系而不是**与**。
`办护照要多久` 三票全 0 → 拒答；`办读者证要交多少押金` 覆盖率只有 0.39，但条款命中率 0.39 → 放行。


### 4. 两路召回取并集，而不是串行重排

向量擅长口语改写（「书丢了咋赔」→ 遗失赔偿），BM25 擅长专有名词和条款编号（「3.1」「索书号」）。
串行重排会让弱的那一路拖累强的那一路，所以先各自取 `top_k × 3` 再并集，最后统一加权。

权重是可配的，但有个坑：`enable_dense=false` 时向量分恒为 0，若仍按 `0.65 / 0.35` 加权，
混合分上限只有 0.35，会被 `score_threshold=0.30` 卡掉绝大多数正确条款。
所以纯 BM25 模式必须把权重压成 `0 / 1.0`（`config/local.yaml` 里已注释说明）。

### 5. 权限过滤放在召回之后

Chroma 的 metadata 只接受标量，`roles` 是数组存不进去；而且「数组包含」没有可靠算子。
32 条切块全量做 Python 过滤的代价可以忽略，还能避免越权块抢占 `top_k` 名额。

---

## 数据即配置

业务知识全部在 `data/`，换一个领域不需要动任何 `.py` 文件：

| 文件 | 作用 |
|---|---|
| `intent.json` | 意图清单：intent_id / 页面 / 别名 / 易混组 |
| `route.json` | 页面清单：名称、模块、路由模板、是否支持语音跳转 |
| `permission.json` | 角色 → 可访问页面 |
| `entity.json` | 同义词表：「我要预约」→「预约」，「书破了」→「赔偿」 |
| `ambiguity_map.json` | 上位词 → 组内细分意图 |
| `docs_index.json` | 文档目录与章节 → 页面映射 |
| `docs/*.md` | 规章正文 |
| `chunks.jsonl` | 检索语料（`python tools/build_chunks.py` 重建） |

改完数据跑 `python tests/smoke.py` 就知道有没有破坏。

`entity.json` 有个必须遵守的规则：**变体不能和 `intent.json` 的别名重复**。
因为 `text_preprocess` 会把变体替换成标准词，如果「自习座位」既是一个别名又是「座位」的变体，
「打开自习座位」会被归一成「打开座位」，反而把能命中的 4 字别名截断成 2 字，导航直接失效。
这个坑是实测踩出来的，`tools/explain.py` 能一眼看出来。

---

## 能力分级

三层能力可以独立开关，缺哪层都不影响其他层工作：

| 层级 | 依赖 | 提供什么 | 关闭后果 |
|---|---|---|---|
| L0 基础 | 无（4 个纯 Python 包） | BM25 检索、别名表导航、权限、歧义、多轮确认 | —— |
| L1 向量 | `sentence-transformers` + `chromadb` + bge-small 模型 | 口语改写召回，混合打分 | 覆盖率略降，依赖字面重合 |
| L2 大模型 | 本机 [Ollama](#安装-ollama)（`qwen2.5:1.5b-instruct`） | 意图理解的主力召回 | 只剩别名表能召回，说法必须接近页面名 |

L2 是默认链路的一部分（`快速开始` 第 3 步就要求装）；L1 是可选的增强项，仓库不随附那 90 MB 的向量模型，
默认 `enable_dense: false`，按 L0+L2 运行。20 条用例在这个配置下全部通过。

开启 L1：

```bash
pip install sentence-transformers chromadb
python -c "from huggingface_hub import snapshot_download as d; d('BAAI/bge-small-zh-v1.5', local_dir='models/bge-small-zh-v1.5')"
# 然后改 config/local.yaml：enable_dense: true，dense_weight: 0.65，lexical_weight: 0.35
```

开启 L2：

```powershell
ollama pull qwen2.5:1.5b-instruct
ollama list                     # 确认模型在
```

服务通常装完就在后台跑着，不需要手动 `ollama serve`。

---


## 排查工具

`tools/explain.py` 把一句话在每一层的中间结果打出来，调的都是真实函数：

```
$ python tools/explain.py "办读者证要交多少押金"

[1] 归一化：办读者证要交多少押金
[2] 模型候选：NAV_READER_CARD_LOST(0.85)、NAV_READER_CREDIT(0.95)
    置信度过滤    NAV_READER_CARD_LOST(0.85)、NAV_READER_CREDIT(0.95)
    字面锚定     NAV_READER_CARD_LOST(0.85)      ← READER_CREDIT 无字面依据被丢
    ...
[3] 导航判定：ok
[4] 知识检索
    语料覆盖率 0.39，未收录词 ['证要']
    BM25 DOC03-31     4.51  读者证办理与权限管理 > 3.1 办证条件与材料
    命中块：['DOC03-31', 'DOC03-34']
```

---

## 实测结果

`python tests/smoke.py` → **20/20**

覆盖六类行为：知识问答+跳转引导 9 条、明确导航 3 条、跨角色权限 2 条、组级歧义 2 条、拒答 2 条、多轮状态机 3 条
（确认跳转 / 取消跳转 / 歧义选择）。

多轮用例全部使用独立 `session_id`。共用 session 会让上一条的 pending 状态串到下一条，结果不可复现。

---

## 已知不足

写在这里而不是藏起来：

1. **实体表与别名表会互相打架**。`preprocess` 做单次最长匹配替换，如果变体恰好是别名的一部分，
   长别名会被截短。目前靠人工检查保证不重叠，没有自动校验。
2. **「办读者证」和「补办读者证」分不开**。两者公共子串都是 4 字，字面锚定无法区分，
   `办读者证要交多少押金` 会导航到「挂失与补办」。这是 1.5B 模型的精度上限，换大模型可解。
3. **答案拼接只保留 top1 的 0.9 倍以上**。`context_score_ratio: 0.90` 偏严，
   有时第二段更关键的条款被截掉（押金就吃过这个亏）。
4. **会话存在进程内存里**。重启即丢，多实例部署需要换 Redis。
5. **没有做流式输出**。整条链路是非流式的，长答案会有等待感。

---

## License

MIT。仓库内的图书馆数据（24 个页面、5 份规章、27 条条款）均为虚构，与任何真实机构的制度无关。