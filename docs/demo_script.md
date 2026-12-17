# 演示视频录制手册

这份文档解决四件事：**演示前要装什么**、**演示的是什么数据**、**要覆盖哪些分支**、**怎么录成 GIF**。

照做即可，不需要额外理解代码。

---

## 零、演示前：三件事

### 1. 建一套独立环境（只做一次）

**不要复用其他项目的 venv**。原因很实际：录屏时如果命令行里出现
`D:\别的项目\venv\Scripts\python.exe cli.py`，观众第一反应是"这 demo 跑在别人项目上"，
反而削弱了"clone 就能跑"的说服力。建独立环境，画面里只有一个干净的 `python`。

```powershell
# 在哪里：Windows Terminal，工作目录切到演示仓
cd D:\IDEAProjects\intent-rag-demo

# 用系统里真实的 Python 3.9+（本机是 D:\Python311）
D:\Python311\python.exe -m venv .venv

# 激活 —— 提示符前面会出现 (.venv)，录屏时正好证明这是独立环境
.venv\Scripts\Activate.ps1

# 装依赖（要求清华源的话：-i https://pypi.tuna.tsinghua.edu.cn/simple）
pip install -r requirements.txt
```

装完应该看到这 5 个包：

```
fastapi  uvicorn  PyYAML  jieba  requests
```

> **坑 1**：PowerShell 默认禁止运行脚本，`.venv\Scripts\Activate.ps1` 会报
> 「因为在此系统上禁止运行脚本」。执行一次 `Set-ExecutionPolicy -Scope Process Bypass` 即可，只影响当前窗口。
>
> **坑 2**：机器上装过多个 Python 时，`python -m venv` 可能用了旧版本。
> 用 `D:\Python311\python.exe -m venv .venv` 显式指定更稳；建完用 `.venv\Scripts\python.exe --version` 核对。
>
> **坑 3**：如果 `pip install` 之后 `python cli.py` 报 `No module named 'requests'`，
> 说明 requirements 没装全，重新 `pip install -r requirements.txt` 再试。

### 2. 启动 Ollama（S1–S10 需要）

意图识别靠本地小模型，**必须装**。不装的话只剩别名表字面召回，
「办读者证要交多少押金」这类口语会明显变差。

```powershell
# 装过一次就不再需要：https://ollama.com/download
# 安装后随登录自启，不用手动 ollama serve。
# 如果误敲了 ollama serve 报 "bind: Only one usage of each socket address"，忽略即可。

ollama list                          # 确认 qwen2.5:1.5b-instruct 在列
ollama pull qwen2.5:1.5b-instruct    # 不在就拉，约 1 GB
```

确认服务通：

```powershell
curl.exe http://127.0.0.1:11434/api/tags
```

> 注意 PowerShell 里 `curl` 是 `Invoke-WebRequest` 的别名，参数不兼容，必须写 `curl.exe`。

### 3. 开录前自检

在演示仓目录执行，三条都过了再开录：

```powershell
# ① 20 条用例全绿
python tests\smoke.py --quiet

# ② 意图识别在线（最后一行应该是候选意图，不是空列表 []）
python -c "from adapter.local_adapter import predict_intent; print(predict_intent('打开研讨间预约',''))"

# ③ 工作区干净，没有临时文件会被录进去
git status --short
```

第 ② 条如果返回 `[]`，说明 Ollama 没起或模型名不对，去 `config/local.yaml` 核对 `ollama.model_name`。

### 4. 录完收尾

```powershell
deactivate          # 退出虚拟环境
```

`.venv/` 已经在 `.gitignore` 里，不会被提交，也不会撑大仓库。

---

## 一、演示数据是什么

仓库里没有任何真实业务数据。所有内容是一套**虚构的大学图书馆**制度，共四个层级：

### 1. 24 个功能页面（`data/route.json`）

这些是"导航"的目的地，也是权限校验的对象。

| 模块 | 页面（page_key → 中文名） |
|---|---|
| 读者服务 6 个 | `reader_register` 读者证办理 · `reader_card_lost` 挂失与补办 · `reader_card_cancel` 注销与退证 · `reader_info` 个人信息 · `reader_credit` 信用分查询 · `reader_record` 借阅记录与证明 |
| 借阅流通 7 个 | `borrow_checkout` 借书登记 · `borrow_return` 还书登记 · `borrow_renew` 续借申请 · `borrow_reserve` 图书预约 · `borrow_overdue` 逾期处理 · `borrow_transfer` 通借通还 · `cat_recommend` 新书推荐 |
| 馆藏管理 5 个 | `cat_search` 馆藏检索 · `cat_catalog` 编目加工 · `cat_shelf` 典藏分配 · `cat_inventory` 馆藏盘点 · `cat_weed` 剔旧下架 |
| 空间设备 6 个 | `space_seat` 座位预约 · `space_room` 研讨间预约 · `space_locker` 存包柜使用 · `device_selfcheck` 自助借还机 · `device_repair` 设备故障报修 · `eresource_access` 电子资源访问 |

其中 `reader_card_cancel`（注销退证）和 `cat_weed`（剔旧下架）**不支持语音直达**——
不可逆操作只给知识、不跳页面，这是刻意设计的，演示里会用到。

### 2. 5 份规章 27 节（`data/docs/`）

知识问答的语料，也是"答案必须来自原文"的证据来源。

| 文档 | 节数 | 覆盖内容 |
|---|---|---|
| DOC01 借阅与续借规则 | 6 | 借阅额度、借期与续借、预约取书、逾期处理、通借通还、借阅证明 |
| DOC02 遗失损毁赔偿管理办法 | 4 | 遗失赔偿、污损赔偿、办理流程、减免争议 |
| DOC03 读者证办理与权限管理 | 5 | 办证条件、证件类型、挂失补办、注销退证、权限分级 |
| DOC04 馆藏维护与图书加工 | 6 | 验收、编目、典藏、剔旧、盘点、修复 |
| DOC05 阅览室与设备使用规范 | 6 | 座位、研讨间、自助设备、电子资源、阅览秩序、存包柜 |

切块后是 32 条（27 条正文 + 5 条文档概览），共 4,984 字。

### 3. 8 组歧义词（`config/local.yaml` 的 `ambiguity_keywords`）

用户只说一个上位词时，系统不猜，反问他选哪个。这是演示里最容易讲出彩的一段。

| 上位词 | 反问卷出的候选 |
|---|---|
| 预约 | 图书预约 / 座位预约 / 研讨间预约 |
| 借还书 | 借书登记 / 还书登记 / 自助借还机 |
| 办证 | 读者证办理 / 挂失与补办 / 注销与退证 |
| 查询 | 馆藏检索 / 个人信息 / 信用分查询 / 借阅记录与证明 |
| 馆藏 | 馆藏盘点 / 编目加工 / 典藏分配 / 剔旧下架 |
| 设备 | 自助借还机 / 设备故障报修 |
| 空间 | 座位预约 / 研讨间预约 / 存包柜使用 |
| 借阅 | 借书登记 / 续借申请 / 逾期处理 / 通借通还 |

### 4. 3 个角色（`data/permission.json`）

| 角色 | 可访问页面 | 用途 |
|---|---|---|
| 读者 | 18 / 24 | 默认演示角色 |
| 馆员 | 22 / 24 | 演示"同一句话换个身份结果不同" |
| 系统管理员 | 24 / 24 | 全权限，也用于诊断时绕过条款角色限制 |

另有 `data/entity.json` 的 14 组同义词（「我要预约」→「预约」、「书破了」→「赔偿」），
让口语说法能落到标准词上。

---

## 二、要覆盖的分支

系统一共 8 个响应码和 2 种确认类型，下面这张表证明每一条都有对应场景。

| 分支 | code | 关键字段 | 对应场景 |
|---|---|---|---|
| 待确认跳转（说"打开 XX"） | 4 | `need_confirm=true` `confirm_type=nav` | S2 |
| 待确认跳转（答完知识顺带问） | 4 | `need_confirm=true` `confirm_type=faq_jump` | S1、S10 |
| 已跳转 | 0 | `need_jump=true` | S2 |
| 无权限 | 1 | `target_page_key` 有值 | S6 |
| 组级歧义 | 2 | `ambiguity_options` 非空 | S4、S5 |
| 纯知识（有答案不跳转） | 3 | `answer` 非空 | S9 |
| 未识别 / 拒答 | 3 | `answer` 为空或兜底话术 | S8 |
| 已取消 | 5 | —— | S3 |
| 已超时 | 6 | `/bot/confirm/status` 返回 `expired=true` | S11 |

---

## 三、逐条录制脚本

一共 12 幕。每幕都给了准确的输入和预期输出，**照抄即可**。

**怎么跑**：在演示仓目录执行 `python cli.py`（默认角色 = 读者），然后按顺序敲下面的输入。
S7 在同一个窗口里用 `role 馆员` 原地切换，S12 是单独一条命令，其余全在同一个窗口完成。

**每幕之间输入 `reset` 清会话**。cli.py 支持这个命令——同一个会话里连续问，
上一条的"待确认"状态会串到下一条，录出来就是错的。

> 每条用**独立的会话**。同一个会话里连续问，上一条的"待确认"状态会串到下一条。

### S1 · 问知识，答完顺带问要不要去页面（faq_jump）

```
你：借期是多久
```

预期：

```
[待确认跳转] 【问答】普通图书借期 30 天；新书借期 14 天，到期不得续借；工具书、年鉴、
期刊合订本仅限馆内阅览，不外借。每册图书可续借 2 次，每次延长 30 天……
（依据：DOC01-12《借阅与续借规则》借阅与续借规则 > 1.2 借阅期限与续借）
【确认】是否要跳转到【续借申请】页面查看？
  目标页面：续借申请（borrow_renew）
```

**讲解点**：答案是从条款原文里**抽**出来的，末尾带条款编号，不是模型生成的。
所以"0.1 元""30 天"这类数字不会错。

### S2 · 明确说"打开"→ 先确认，再真跳

```
你：打开研讨间预约
你：确认
```

预期第一句：`【确认】识别到您想要跳转至【研讨间预约】页面，是否确认跳转？`
第二句：`[已跳转] 【导航】已为您打开【研讨间预约】`，`code=0`、`need_jump=true`

**讲解点**：`confirm_type` 从 `faq_jump` 变成 `nav`，文案也不同——
一个是"是否要跳转到…查看"，一个是"识别到您想要跳转至…是否确认"。这是两件事。

### S3 · 拒绝跳转

```
你：打开研讨间预约
你：取消
```

预期：`[已取消] 【导航】已取消页面跳转`，`code=5`

### S4 · 只说一个词 → 反问，选完再走

```
你：我要预约
你：第二个
```

预期第一句：`【导航】匹配到多个页面，请回复：第一个 / 第二个`，列出 3 个候选
第二句：`【确认】识别到您想要跳转至【图书预约】页面，是否确认跳转？`

**讲解点**：这是整个项目最想展示的一点——**歧义不猜**。
用户只说"预约"，背后可能是图书、座位、研讨间三个完全不同的页面，猜错就是跳错页面。

### S5 · 选项回复了无效内容

```
你：我要预约
你：嗯嗯
```

预期：`【导航】未识别您的选择，请回复：第一个 / 第二个`，候选重新列一遍

**讲解点**：不丢弃上下文，也不瞎猜，重新问一次。

### S6 · 越权访问

```
你：打开编目加工          （当前角色：读者，默认就是）
```

预期：`[无权限] 【导航】您没有【编目加工】页面的访问权限，请联系管理员开通`，`code=1`

### S7 · 同一句话换个身份

**不退出，原地切角色**：

```
你：role 馆员
已切换为：馆员（会话已重置）

你：打开编目加工
```

换回去就输入 `role 读者`；只输入 `role` 会显示当前角色和可选值。

预期：`[待确认跳转] 【确认】识别到您想要跳转至【编目加工】页面，是否确认跳转？`

**讲解点**：S6 和 S7 的输入一字不差，只有角色不同。
权限判断发生在**导航命中之后、跳转执行之前**，而且确认那一刻会**再校验一次**（防止确认期间角色被改）。

### S8 · 拒答：知识库里没有的业务

```
你：办护照要多久
```

预期：`[未识别] 【问答】未在规章文档中检索到相关条款，建议咨询服务台确认。`

**讲解点**：这是最能证明"不会胡说"的一幕。
三票门控（语料覆盖率 / 语义相似度 / 条款命中率）全部低于阈值才会拒答，
所以"办读者证要交多少押金"这种覆盖率只有 0.39 的**不**会被误拒。

可以紧接着再问一句做对照：

```
你：今天天气怎么样
```

### S9 · 有答案，但故意不给跳转

```
你：打开注销与退证
```

预期：`【问答】退证须满足三个条件：归还全部外借图书、结清逾期费、结清赔偿款……`，
**没有**"是否确认跳转"，`need_jump=false`

**讲解点**："注销退证"和"剔旧下架"是不可逆操作，配置里 `can_voice_jump: false`。
系统只讲规则，不给你一条语音直达的路。这是产品判断，不是能力缺失。

### S10 · 问"怎么用"不会被当成命令

```
你：续借怎么用
```

预期：先给条款答案，再问 `【确认】是否要跳转到【续借申请】页面查看？`

如果加上明确动词，行为就变：

```
你：打开续借申请
```

预期：直接 `【确认】识别到您想要跳转至【续借申请】页面，是否确认跳转？`（`confirm_type=nav`）

**讲解点**：`怎么用 / 如何操作 / 是什么 / 有哪些` 这类问句会被"疑问句抑制"拦下来，
只给知识、不抢着导航。这个坑很真实：小模型会把问句也标成 0.95 的导航意图。

### S11 · 超时（需要临时改一个数字）

编辑 `config/local.yaml`，把 `confirm.expire_seconds` 从 `300` 改成 `5`：

```
你：打开研讨间预约
（等 6 秒，什么都不输入）
你：借期是多久
```

预期：第二次输入时先回一句 `跳转确认已超时，本次跳转取消`，然后正常回答新问题。

录完记得改回 `300`。

**讲解点**：超时不是简单丢弃，而是"取消本次跳转 + 继续处理这句话"，
避免用户等太久后重新说一遍。前端还可以轮询 `/bot/confirm/status/{session_id}` 主动拿超时提示。

### S12 · 链路透视（这一条最能体现工程能力）

```
python tools/explain.py "办读者证要交多少押金"
```

预期会打印每一层的中间结果：

```
[1] 归一化：办读者证要交多少押金
[2] 模型候选：NAV_READER_CARD_LOST(0.85)、NAV_READER_CREDIT(0.95)
    字面锚定     NAV_READER_CARD_LOST(0.85)      ← READER_CREDIT 无字面依据被丢
[3] 导航判定：ok
[4] 知识检索
    语料覆盖率 0.39，未收录词 ['证要']
    BM25 DOC03-31     4.51  读者证办理与权限管理 > 3.1 办证条件与材料
    命中块：['DOC03-31', 'DOC03-34']
```

**讲解点**：可以看到模型的幻觉是怎么被一道一道干掉的。
这一条放在视频最后，比任何 PPT 都有说服力。

---

## 四、录制方法

### 1. 先把终端设置好

用 **Windows Terminal**（不要用老的 PowerShell 控制台，中文和颜色都会糊）。

| 项 | 设置 |
|---|---|
| 字体 | `更纱黑体 Mono SC`（中英文等宽，否则表格会错位）；没有就 `Cascadia Mono` + 中文回退 |
| 字号 | 16 – 18 |
| 主题 | 深色（One Half Dark / Campbell） |
| 窗口 | 约 110 列 × 30 行，别全屏，留出边距更耐看 |
| 透明度 | 关掉，录 GIF 时半透明会变成噪点 |

录制前执行：

```powershell
cd D:\IDEAProjects\intent-rag-demo
$env:PYTHONIOENCODING="utf-8"
Clear-Host
```

### 2. 选一个录制工具

**方案 A：ScreenToGif（推荐，直接出 GIF）**

1. 下载 <https://www.screentogif.com/> 的 portable 版，解压运行（不用装）
2. 点「录像机」→ 选中「窗口」模式 → 拖到终端窗口上
3. 帧率设为 **15**（30 帧会让文件大一倍，终端内容变化慢，15 帧足够）
4. 点「录制」→ 照第三节演完 → 按 F8 停止
5. 在编辑器里删掉头尾的空白帧（拖选 → 删除）
6. 「另存为」→ GIF

优点：不用命令行，体积压缩得比 ffmpeg 默认好。
缺点：长视频（>40 秒）文件还是容易超 10MB，所以要分段。

**方案 B：Win+G 录 mp4，再用 ffmpeg 转**

1. `Win + G` 打开 Xbox Game Bar → 点「录制」（默认录当前窗口）
2. 录完视频在 `C:\Users\<你>\Videos\Captures\`
3. 转 GIF（见下一节）

优点：可录 60 秒以上、画质高，mp4 可以直接传 B 站/知乎。
缺点：多一步转码。

### 3. ffmpeg 转 GIF（方案 B 用）

先装 ffmpeg（`winget install Gyan.FFmpeg`，或去 gyan.dev 下压缩包解压加到 PATH）。

**两步法**（体积最小）：

```powershell
# 第一步：先生成调色板，颜色量化后再编码，文件能小一半
ffmpeg -i demo.mp4 -vf "fps=12,scale=1000:-1:flags=lanczos,palettegen=max_colors=96" -y palette.png

# 第二步：用调色板编码
ffmpeg -i demo.mp4 -i palette.png -lavfi "fps=12,scale=1000:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=3" -loop 0 -y demo.gif
```

**清元数据**（GIF 本身字段少，但 mp4 会带设备信息，转完清一遍更稳妥）：

```powershell
ffmpeg -i demo.gif -map_metadata -1 -fflags +bitexact -c:v gif -f gif -y demo_clean.gif
```

**体积压不住时**，按这个顺序调：

1. `fps=12` → `fps=8`
2. `scale=1000` → `scale=800`
3. `max_colors=96` → `64`
4. 实在不行就截短，只留最关键的 15 秒

目标：**单个 GIF < 8MB**，GitHub README 里加载才不会卡。

### 4. 录完先自己检查一遍

```powershell
# 看时长、分辨率、体积
ffprobe -v error -show_entries format=duration,size -show_entries stream=width,height -of default=noprint_wrappers=1 demo_clean.gif
```

逐条确认：

- [ ] 路径栏显示的是 `D:\IDEAProjects\intent-rag-demo`，不含任何公司名
- [ ] 没有微信 / QQ / 邮件通知弹出来
- [ ] 没有露出其他窗口或桌面文件
- [ ] 中文没有乱码（出现 `????` 说明 `PYTHONIOENCODING` 没设）
- [ ] 每一条命令的输入和输出都完整落在画面里，没有被截断

---

## 五、放哪里

| 文件 | 放哪 | 用途 |
|---|---|---|
| `docs/demo.gif` | README 顶部 | 15–20 秒精华版：S1 + S4 + S8，三个镜头讲清「会答、会问、会拒」 |
| `docs/demo-full.mp4` | GitHub Release 附件 / B 站 / 知乎 | 60–90 秒完整 12 幕，CSDN 文章里嵌链接 |
| 截图 3–5 张 | CSDN 正文 | GIF 在部分平台不自动播放，静态图兜底 |

建议分三段录，而不是一口气录 90 秒：

- **第一段（S1–S4）**「正常路径」：问知识 → 答完问要不要去 → 确认跳转 → 歧义反问
- **第二段（S5–S9）**「护栏」：无效选择 → 越权 → 换角色 → 拒答 → 不可逆操作不给直达
- **第三段（S10–S12）**「边界与可解释」：疑问句不当命令 → 超时 → 链路透视

每段 20–30 秒，各自独立成 GIF，README 里按顺序放，读者看到的是一个完整的能力矩阵。

---

## 附：录制前自检清单

```powershell
# 1. 用例全绿（20/20）才开录
python tests\smoke.py --quiet

# 2. Ollama 在跑（S1–S10 的意图识别依赖它）
#    注意 PowerShell 里 curl 是 Invoke-WebRequest 的别名，要写成 curl.exe
curl.exe http://127.0.0.1:11434/api/tags

# 3. 没有残留的临时文件
git status --short
```

如果 Ollama 没启动，导航会退化成"只能靠别名表字面召回"，
`我要预约`、`打开研讨间预约` 还能用，但 `办读者证要交多少押金` 这类口语会明显变差——
**别在这种状态下录**。检查顺序：`ollama list` 有没有模型 → `curl.exe` 端口通不通 →
`config/local.yaml` 的 `ollama.model_name` 对不对。