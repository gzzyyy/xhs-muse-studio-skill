# 从分享链接采集

用户可以粘贴一条或多条链接，也可以粘贴包含链接的完整分享文案。识别淘宝商品页、`e.tb.cn` 分享链接、小红书笔记页及 `xhslink.com` 笔记和商品分享链接。

在 Skill 目录安装一次浏览器依赖。可用本机的 Edge 或 Chrome，也可安装 Playwright 的 Chromium。

```powershell
python -m pip install -r requirements-capture.txt
python -m playwright install chromium
```

```powershell
python scripts/studio.py --workspace '<工作区>' capture-link '<分享文案一>' '<分享文案二>'
python scripts/studio.py --workspace '<工作区>' capture-link --from-file shares.txt --links-only
```

- `--from-file` 接受 UTF-8 文本。每次最多处理十条去重后的链接。
- `capture-link` 用独立浏览器会话打开目标页，读取公开展示的文字、图片和页面预览图。缺少公开内容时报告页面状态。
- 成功的来源清单在 `data/link_captures/`。淘宝商品图导入工作区服装库。小红书笔记和商品保存到 `notes/`，商品记录含 `content_type: product`。`--links-only` 只保存来源清单。
- 逐条回复用户标题、条目类型、发现的图片链接数、实际下载数或失败原因。用清单路径或入库位置交付。长链接中用于打开页面的分享参数留在临时请求里。
- 按用户的素材用途选择图片。需要在页面手动选择时，可以使用 [淘宝扩展](taobao-ingest.md) 或 [小红书笔记扩展](xiaohongshu-extract.md)，也可以导入用户给的本地图。

## 用登录会话文件批量采集

请用户在 Skill 目录的终端运行下面第一条命令。在打开的专用浏览器里登录自己的淘宝账号，保持窗口打开，再回到终端按 Enter。小红书使用 `capture-login xiaohongshu --save-session`。命令会输出本地文件路径，会话文件保存在用户主目录的 `~/.xhs-muse-studio/sessions/`，分别为 `taobao.json` 和 `xiaohongshu.json`。

```powershell
python scripts/studio.py capture-login taobao --save-session
python scripts/studio.py --workspace '<工作区>' capture-link --use-session --from-file shares.txt
```

`--use-session` 按链接平台加载本机的文件，同批链接共用一个浏览器，每个平台复用一个登录上下文。它支持无界面运行。只采标题和图片链接时加 `--links-only`，需要本地图就用默认采集。使用自己生成的其他路径时传 `--session-file '<本机会话文件路径>'`，该次只处理同一平台。导出时也可通过 `capture-login taobao --save-session --session-file '<本地路径>'` 指定保存位置。

会话文件相当于登录凭据。让用户提供文件路径或使用默认路径，文件内容留在本机。遇到失效或平台要求验证时，用户可在浏览器重新登录并导出。登录命令支持 `--open '<分享链接>'`，可以直接在专用浏览器打开需要处理的商品或笔记。

## 用浏览器采集

`capture-login taobao` 打开专用浏览器。登录后关闭窗口，再运行 `capture-link --use-saved-login '<分享文案>'`。加 `--visible` 可以看采集过程。小红书使用 `capture-login xiaohongshu`。

用户指定内置浏览器或已经打开目标页面时，可用宿主提供的浏览器工具读取当前页的可见标题、正文和图片，按 [淘宝清单](taobao-ingest.md) 或 [小红书清单](xiaohongshu-extract.md) 保存后导入。桌面 Chrome 和 Edge 也可用对应扩展预览和导出。登录和验证码通过平台界面完成。
