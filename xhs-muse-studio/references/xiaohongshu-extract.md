# 小红书公开笔记导入

收到笔记链接、商品链接或分享文案时，先走 [链接采集](capture-link.md)。需要在已打开的笔记页手动查看或勾选图片时，使用下面的扩展。

## 预览并导出当前笔记

1. 在 Chrome 或 Edge 打开 `chrome://extensions` 或 `edge://extensions`，开启开发者模式，选择「加载已解压的扩展」，选中本 Skill 的 `tools/xiaohongshu-extension/` 目录。
2. 在浏览器中打开一条公开笔记的详情页，例如 `/explore/<笔记 ID>`。等待标题、正文或图片显示。如果页面提示登录、访问受限或安全验证，在该页面停止提取。
3. 点击扩展图标，再点击「预览当前笔记」。核对来源、标题、正文、话题和作者，按需取消勾选图片链接。扩展读取当前显示在笔记图片区域里的图片，轮播图要先在页面中切换到需要的那一张。
4. 点击「导出 JSON」，将 `xiaohongshu-<笔记 ID>.json` 保存到本地。每份扩展导出文件包含一条笔记。

扩展通过 `activeTab` 和 `scripting` 获取当前标签页的临时访问权限。读取范围限于当前公开详情页中已经渲染的笔记元素。图片链接使用官网公开图片域名，去除查询参数与片段，跳过带访问凭据或签名参数的链接。预览显示图片链接，导出只创建本地 JSON 文件。临时访问权限的说明见 [Chrome 扩展 activeTab 文档](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab)。

## 保存有权限使用的图片

需要图片文件时，可使用浏览器的「图片另存为」保存有权使用的图片，把图片和 JSON 放到同一目录，例如将图片放在 JSON 旁的 `images/` 子目录。为该张图片填写 `path`，使用相对路径 `images/photo-01.webp`。可以保留 `url` 作为来源记录。图片域名的链接可能失效，离线导入以本地文件为准。

```json
{
  "schema_version": 1,
  "source": "xiaohongshu",
  "items": [
    {
      "source_url": "https://www.xiaohongshu.com/explore/65ae0d75000000000b02cafe",
      "note_id": "65ae0d75000000000b02cafe",
      "title": "窗边的自然光人像",
      "body": "下午从侧面进光，可以把椅子移到窗边试拍。",
      "hashtags": ["人像摄影", "自然光"],
      "author": "示例作者",
      "images": [{"path": "images/photo-01.webp", "kind": "note"}]
    }
  ]
}
```

## 导入本地工作区

在 Skill 目录运行以下命令。默认读取本地清单及其中的本地图片，即使清单只有文案和远程图片链接，也可以离线导入。

```bash
python scripts/studio.py --workspace "./work" xhs-import "./downloads/xiaohongshu-65ae0d75000000000b02cafe.json"
```

需要下载清单中的公开图片链接时，显式添加 `--download`。遇到失效链接、登录提示或访问限制时，保留已导入的文案和来源，有本地图片时再补齐 `path`。

```bash
python scripts/studio.py --workspace "./work" xhs-import "./downloads/xiaohongshu-65ae0d75000000000b02cafe.json" --download
```

## 用于动作、场景和文案

- **动作参考** 先把可用的动作参考图放进一个目录，运行 `pose-scan <image-dir>`，完成动作标注后用 `pose-upsert <annotations.json>` 入库。
- **场景参考** 把有权限使用的场景图放进一个目录，运行 `import-assets background <image-dir>`，再在场景索引补充光线、机位等信息。
- **文案参考** 从标题、正文和话题中提炼选题、开头和信息顺序，按 [小红书文案规则](copy-rules.md) 为自己的素材写一版文案。

上述 CLI 子命令与 `xhs-import` 共用 `python scripts/studio.py --workspace "./work"` 前缀。
