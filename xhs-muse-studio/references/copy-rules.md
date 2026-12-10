# 小红书图文文案

先看实际成片，再选一个具体画面细节。语气简短、自然，允许只留标题和话题。避免虚构实拍经历、地址、商品属性或效果。禁止营销套话、硬性互动、引流和绝对化描述。

- 写三个不同角度的候选标题，优先 3–12 字，上限 20 字。选一个写入 `selected_title`。
- 正文默认 0–45 字。可选画面细节包括颜色、材质、天气或灯光。可用留白或单句，无需重复标题。
- 默认用 1–5 个贴合画面的话题。首评留空，确有补充时控制在 15 字以内。
- 在 `copy.json` 里保留 `ai_disclosure: true`，并可用 `copy_tags` 记录选用的风格。

```json
{
  "title_candidates": [
    {"title": "夜蓝", "formula": "imagery_short"},
    {"title": "灯一亮 裙子就蓝了", "formula": "casual_whisper"},
    {"title": "after dark", "formula": "ins_english_symbol"}
  ],
  "selected_title": "夜蓝",
  "body": "裙摆在灯下有一点细闪",
  "hashtags": ["#礼服穿搭", "#一字肩长裙", "#夜景人像"],
  "first_comment": "",
  "ai_disclosure": true,
  "copy_tags": {"voice_mode": "real_human_casual", "cta_type": "none_organic"}
}
```

把此页复制到素材工作区的 `copy-rules.md` 可以改写语气、禁用词、栏目和选题。若同时更改校验长度，另在同一目录填写 `copy-limits.json`，例如 `{"title_max":18,"body_max":30,"tags_min":1,"tags_max":3,"first_comment_max":10}`。标题最高 20 字，机器校验仍要求三个候选和 AI 生成声明。
