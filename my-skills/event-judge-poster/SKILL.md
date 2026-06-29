---
name: event-judge-poster
description: |
  有主办方/机构背书的活动中的人物评审/嘉宾海报生成。当用户提供人物照片、姓名、头衔以及活动主办方 logo，要求生成 4:3 横版杂志风格的人物海报时使用。
  典型触发场景：活动评审海报、嘉宾介绍海报、主办方人物宣传海报。
  关键词：评审海报、嘉宾海报、活动海报、评委海报、人物宣传、重磅评审。
agent_created: true
---

# Event Judge / Guest Poster Generator

有主办方/机构背书的活动中的人物评审/嘉宾海报生成。4:3 横版，现代杂志编辑风格，
暖色调（象牙白底 + 酒红标题），左侧人物半身像（不露脚），右侧文字信息 + 底部机构 logo。

**核心依赖**：`baoyu-image-gen` skill（GPT Image 2 生成）。

**关键规则**：
- 所有文字必须为繁體中文
- 人物构图为胸像/半身像裁切，不显示腿部脚部
- 机构 logo 通过 `--ref` 传入，prompt 中仅提及名称

## 工作流程

### Step 1：準備目錄與參考圖

```bash
mkdir -p cover-image/{slug}-poster/{refs,prompts}
cp 人物照片.jpg cover-image/{slug}-poster/refs/ref-01-{slug}.jpg
# 從已完成的同系列海報複製 logo：
cp cover-image/{existing-poster}/refs/ref-02-logo-*.png cover-image/{slug}-poster/refs/
cp cover-image/{existing-poster}/refs/ref-03-logo-*.png cover-image/{slug}-poster/refs/
cp cover-image/{existing-poster}/refs/ref-04-logo-*.jpg cover-image/{slug}-poster/refs/
```

### Step 2：生成 Prompt 文件

寫入 `cover-image/{slug}-poster/prompts/cover-v1.md`。

使用 `references/prompt-template.md` 作為模板，替換所有 `{PLACEHOLDER}`。

**頭銜格式化規則**：
- 每行一個頭銜，用「」包裹
- 頭銜少於 3 個 → 用豎線或圓點分隔
- 頭銜多於 5 個或內容較長 → 用「資歷認證」+「教學經驗」分組，卡片式排版

**繁体字精确性**（prompt 末尾必须加入此段）：
```
## 繁體字精確提醒
以下字詞必須精確無誤：
- 「評委」不能寫成「评委」
- 「評判」不能寫成「評委」
- 「虚擬」不能寫成「虚拟」
- 「聯繫」不能寫成「联系」
```

### Step 3：執行生成

```bash
bun <baoyu-image-gen>/scripts/main.ts \
  --promptfiles cover-image/{slug}-poster/prompts/cover-v1.md \
  --image cover-image/{slug}-poster/cover.png \
  --provider openai --model gpt-image-2 \
  --ar 4:3 --quality 2k \
  --ref cover-image/{slug}-poster/refs/ref-01-{slug}.jpg \
  --ref cover-image/{slug}-poster/refs/ref-02-logo-*.png \
  --ref cover-image/{slug}-poster/refs/ref-03-logo-*.png \
  --ref cover-image/{slug}-poster/refs/ref-04-logo-*.jpg
```

### Step 4：呈現結果

使用 `present_files` 展示生成的 `cover.png`。

### Step 5：迭代修正

- **錯字修正**：在 prompt 中精確修改該字 → 重新執行 Step 3
- **機構名稱調整**：只改 prompt 中對應那一行 → 重新執行
- **人像裁切**：修改 prompt 中人像描述（胸像 vs 全身） → 重新執行
- **頭銜增刪**：修改 `{TITLES_BLOCK}` → 重新執行

## 踩過的坑（避免重犯）

| 問題 | 根因 | 解法 |
|------|------|------|
| AI 把「小雨」渲染成「下雨」 | 模型不理解中文多音字/形近字 | prompt 末尾加"逐字精確提醒"，區分形近字 |
| 人物全身照露腳 | prompt 默認"完整顯示人物" | 明確指定"胸像或半身像裁切，不顯示腿部腳部" |
| Logo 位置被文字擠壓 | 文字量過大，佈局擁擠 | 調整頭銜分組策略，減少右側文字密度 |
| 同名機構名稱不一致（學會/協會） | 用戶原始信息即存在歧義 | 每次生成前與用戶確認關鍵術語的精確寫法 |

## 輸出約定

- 生成目錄：`cover-image/{slug}-poster/`
- 輸出文件：`cover.png`
- Prompt 備份：`prompts/cover-v1.md`（後續版本遞增 `v2`, `v3`...）
- 參考圖：`refs/ref-01-*.jpg`（人物）、`ref-0[2-4]-logo-*.png/jpg`（logo）
