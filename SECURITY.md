# 安全说明

本工具需要读取 B 站登录态才能获取完整评论与字幕。登录态由 Cookie 承载，
而 **Cookie 等同于账号控制权**，因此这部分必须讲清楚。

## 凭证存在哪里

| 平台 | 路径 |
|---|---|
| Windows | `%APPDATA%\video-course-miner\config.json` |
| macOS / Linux | `~/.config/video-course-miner/config.json` |

- 目录**在仓库之外**，因此不可能被 `git add .` 顺手提交。
- 文件权限收紧为 `600`（仅当前用户可读写）。Windows 依赖用户配置目录的默认 ACL。
- 文件内容只有 Cookie 与保存时间，**不含账号密码**——本工具从头到尾不接触密码。

## 本工具如何获得凭证

两条路径，都需要你本人授权：

1. **扫码登录（默认）**：调用 B 站官方二维码接口，你用手机 App 扫码确认后，接口返回 Cookie。
2. **手动粘贴**：`python scripts/login.py --sessdata <你的 SESSDATA>`，从浏览器开发者工具复制。

不存在任何把凭证上传到第三方的代码——所有 Cookie 只在本机参与对 `bilibili.com` 的请求。

## 撤销与清理

```bash
python scripts/login.py --logout     # 删除本地凭证文件
```

如果想彻底作废旧凭证（例如怀疑已泄露）：

1. 打开 B 站网页 → 头像 → **账号安全** → **退出全部设备**；
2. 修改密码。

这一步会让已保存的 Cookie 立即失效。

## 如果你要 fork 或提交代码

`.gitignore` 已覆盖以下路径，请不要用 `git add -f` 强行加入：

```
config.local.json
config.json
*.local.json
qr_login.png
.browser-profile/
data/
*.jsonl
meta.json / analysis.json / ranking.json / content.json
```

提交前自查：

```bash
git status --ignored          # 确认凭证类文件处于 ignored 状态
git grep -nE "SESSDATA=|bili_jct="   # 应为空
```

## 一个曾经踩过的坑（已修）

早期版本把 `vars(args)` 原样写进 `meta.json`。若用 `--cookie "SESSDATA=..."` 传入凭证，
它会被明文记录到数据文件里，随后随报告一起进入版本库。

现在 `collect.py` 在写 meta 时会剔除 `cookie` 字段，并把 `out` 路径降级为目录名。
如果你在别处见过类似写法，同样值得检查一遍。

## 限流与账号风险

- 游客态：HTTP `412` 表示 IP 级限流，持续数分钟到数十分钟，冷却即可。
- 登录态：限流可能**波及账号自身**，因此本工具在检测到登录后自动把请求间隔抬到 ≥2.5 秒。

不要为了快而把 `--interval` 调到 1 秒以下。实测把间隔设到 12 秒后，
连续抓取多门课字幕全程零风控——**慢就是快**。

## 报告问题

如果发现安全缺陷（例如某个产物会泄露本地绝对路径、凭证或个人信息），
请开 issue 描述复现步骤，不要公开粘贴真实 Cookie。
