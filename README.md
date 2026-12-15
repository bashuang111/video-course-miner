# video-course-miner

用评论区与弹幕，量化判断一门「速成网课」讲得清不清楚、值不值得看。

A comment-and-danmaku-driven evaluator for Chinese online crash courses — it turns
"do students say this course is any good?" into a reproducible, evidence-backed score.

---

## 这个工具解决什么问题

打开 B 站搜「高数 速成」，会出来几十门课。标题都写「4 小时不挂」「期末必过」，
播放量从几千到几百万。但**播放量高不等于讲得好**，标题里的时长也经常是虚标的。

真正有价值的信息其实就在评论区里：学完的人会说「听不懂」「太快了」「例题太少」
「考了 82 分」「废话太多」。这些判断句比标题、播放量、UP 主粉丝数更接近真实体验。

本项目把这批散落的判断句收集起来，做三件事：

1. **归因**：判断每句话在评价哪个维度（讲得清楚 / 内容实用 / 学习有帮助），正负各计一次；
2. **打分**：按证据量与净平衡度算出可复算的分数，而不是拍脑袋;
3. **出报告**：每个分数都能追溯到具体句子和具体视频，可逐条核对。

## 评分怎么算

三个维度加权：**讲得清楚 40% · 内容实用 30% · 学习有帮助 30%**。

分数对外是**同批次相对分**——`50` 代表"这批课里的中位水平"，不是绝对质量分。
这一点很关键：弹幕里「听不懂」天生比「讲得清楚」高频，如果直接算绝对分，
所有课程都会被压到 15 分左右，失去区分度。

除三维分外还有独立的硬性扣分项：

| 扣分项 | 触发条件 | 上限 |
|---|---|---|
| 广告引流 | 广告/加群话术占比 > 3% | −14 |
| 内容过时 | 「过时/版本旧」类提及 ≥ 2 处且占比 > 0.5% | −8 |
| **标题时长虚标** | 标题宣称时长 / 实际时长 ≥ 1.6× | −6 |

最后一项在实践中非常好用：标题写「4 小时不挂」而实际只有 57 分钟，是速成课最典型的
标题党手法，也是判断一门课是否诚实的低成本强信号。

**置信度独立于分数**：证据句数不足时会标为低置信，不进首选推荐。

## 主要能力

| 脚本 | 能力 |
|---|---|
| `pipeline.py` | 一键跑完采集 → 分析 → 评分 → 内容总结 → 报告 |
| `collect.py` | 采集视频信息、评论、弹幕、字幕 |
| `analyze.py` | 清洗去重、水军/广告过滤、三维句子级归因、关键词判定 |
| `score.py` | 三维评分、相对分归一、置信度、硬性扣分 |
| `summarize.py` | 从字幕提取章节结构、语速、例题密度、考点覆盖 |
| `report.py` | 输出 HTML / Markdown / JSON 三种报告 |
| `login.py` | 终端扫码登录（拿到完整评论与字幕权限） |
| `school.py` | 按「学校 + 课程」检索真题与复习资源，识别引流号 |
| `fetch_subtitles.py` | 慢速补抓字幕（被限流打断后单独恢复） |
| `merge_dataset.py` | 合并多批次采集数据 |

## 快速开始

需要 Python 3.10+。

```bash
git clone https://github.com/bashuang111/video-course-miner.git
cd video-course-miner
pip install -r requirements.txt

# 一键跑完：改关键词即可换学科
python scripts/pipeline.py --keywords "数字电路 速成" "数电 期末" --per-keyword 6 --out ./data/run1
```

输出 `./data/run1/` 下：

- `课程口碑报告.html` — 单文件报告，可离线打开或打印
- `课程口碑报告.md` — Markdown 摘要，便于粘贴
- `dataset.jsonl` / `analysis.json` / `ranking.json` / `content.json` — 各阶段原始产物

## 关于登录

**不登录也能跑。** 游客态下弹幕接口可用（单视频常见数千条），足以支撑统计。
但 B 站未登录时**评论接口每个视频只返回 3 条且无法翻页**，评论证据会大量缺失。

需要完整评论或想抓字幕时，运行：

```bash
python scripts/login.py            # 终端出二维码，手机 B 站 App 扫码
python scripts/login.py --status   # 查看登录状态
python scripts/login.py --logout   # 删除本地凭证
```

凭证处理方式：

- 只保存 Cookie，**从不接触账号密码**；
- 存放位置在**仓库之外**（Windows: `%APPDATA%\video-course-miner\`，macOS/Linux: `~/.config/video-course-miner/`），文件权限 600；
- 采集脚本会自动降速到 ≥2.5 s/请求，避免波及账号本身。

详细安全说明见 [SECURITY.md](SECURITY.md)。

## 已知限制

| 限制 | 说明 |
|---|---|
| 评论需登录 | 游客态每视频仅 3 条，无法翻页 |
| 弹幕接口最易限流 | `dm/list.so` 触发 `412 request was banned` 后需冷却；建议间隔 ≥2.5 s，批量采集分批跑 |
| 字幕覆盖率不足 | 部分视频无 AI 字幕；只抓到部分分P 时报告会标 `partial`，覆盖率仅在已抓范围内成立 |
| 评论区关闭的视频不可评 | 无讨论数据即无证据，直接跳过 |
| 只反映受众观感 | 本工具不判断知识本身是否正确，也不适用于无公开讨论的付费课程 |

## 数据来源与合规

- 仅采集 **B 站公开可访问** 的内容（搜索、视频信息、公开评论、公开弹幕、公开字幕）。
- **不绕过** 登录校验、付费墙、验证码或任何访问控制。
- 用户 UID 一律哈希脱敏，不采集昵称以外的个人信息。
- 请求全程限速并带随机抖动；触发风控即冷却退避，不重试轰炸。
- **仅用于个人学习研究与选课参考**，不得用于批量抓取、数据转售或商业用途。

请自行遵守 [B 站用户协议](https://www.bilibili.com/protocol/) 与 `robots.txt`。
因使用本工具产生的任何后果由使用者自行承担。

## 目录结构

```
video-course-miner/
├── SKILL.md                    # 作为 Agent Skill 使用时的入口说明
├── README.md
├── SECURITY.md
├── requirements.txt
├── references/
│   ├── methodology.md          # 方法论：采集范围、判定依据、评分公式
│   └── lexicon.json            # 评价词典（三维正负词、广告特征、学科白名单）
└── scripts/
    ├── bili_client.py          # 接口封装：限速、缓存、风控退避
    ├── login.py
    ├── collect.py
    ├── analyze.py
    ├── score.py
    ├── summarize.py
    ├── report.py
    ├── school.py
    ├── fetch_subtitles.py
    ├── merge_dataset.py
    └── pipeline.py
```

## 想换学科

词典在 `references/lexicon.json`。冷门学科把它没有的口语表达加进去即可——
比如医学类可以加「背不下来」「口诀好记」，法学可以加「案例讲得透」。

## License

[MIT](LICENSE)
