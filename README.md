# 武宁的 WorkBuddy 技能收集

> Wu Ning's WorkBuddy Skills Collection

## 📂 目录结构

```
wanli-workbuddy-skills/
├── my-skills/       ← 自主开发的 Skill（4 个）
└── installed/       ← 从 Marketplace 安装的 Skill（51 个）
```

---

## 🛠 自主开发 Skill

| Skill | 用途 |
|-------|------|
| `event-judge-poster` | 活动评审/嘉宾海报自动化生成，主办方 logo + 人物照片 → 4:3 杂志风海报 |
| `wechat-ops` | 微信公众号全流程运营：账号管理 → 选题规划 → 写作 → 配图 → 排版 → 发布 |
| `wuning-wechat-writing` | 「武宁说AI」公众号写作：科普设计 + 三栏目 + 标题 + 转发心理学 + 推课规则 |
| `offline-meeting-transcriber` | 离线粤英会议转写：VAD → SenseVoice ASR → ECAPA 说话人区分 → 标点 → 词表+ITN 规整，含环境自初始化。模型权重(2.1GB)不入仓，首次运行自动下载 |

---

## 📦 已安装 Skill（来源分类）

### Baoyu 系列（JimLiu/baoyu-skills）
`baoyu-image-gen`, `baoyu-imagine`, `baoyu-cover-image`, `baoyu-infographic`, `baoyu-diagram`, `baoyu-slide-deck`, `baoyu-comic`, `baoyu-article-illustrator`, `baoyu-image-cards`, `baoyu-xhs-images`, `baoyu-compress-image`, `baoyu-format-markdown`, `baoyu-translate`, `baoyu-post-to-wechat`, `baoyu-post-to-weibo`, `baoyu-post-to-x`, `baoyu-url-to-markdown`, `baoyu-wechat-summary`, `baoyu-youtube-transcript`, `baoyu-danger-gemini-web`, `baoyu-danger-x-to-markdown`, `baoyu-electron-extract`

### 社交媒体 & 营销
`linkedin-api`, `linkedin-automation`, `linkedin-post-audit`, `linkedin-post-generator`, `linkedin-writer`, `ai-marketing-automation`, `logo-generator-skill`

### 内容创作
`humanizer-zh`, `hot-news-summary`, `baidu-hot-monitor`, `url-reader`

### 平台集成
`bmap-cli`, `coze`, `miaoyin-ai-music`

### Marketplace 通用包
`skill_*` 系列共 17 个（含 frontend-dev、cloudbase、pptx-generator、wechat-miniprogram 等）

---

## 🔄 更新方式

```bash
# 自动同步（将 ~/.workbuddy/skills/ 推送到本仓库）
cd wanli-workbuddy-skills
rsync -av --delete ~/.workbuddy/skills/ installed/
git add -A && git commit -m "sync skills $(date +%Y-%m-%d)" && git push
```

---

**维护者**: 武宁 (James Wu)  
**仓库**: https://github.com/JamesWuHK/wanli-workbuddy-skills
