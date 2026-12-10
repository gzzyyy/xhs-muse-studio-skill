# xhs-muse-studio Skill

一个用于小红书图文生图的 Agent Skill。它把素材库、三动作连拍、小红书文案、淘宝服装采集、动作提取和公开笔记提取集中在一个对话入口。

## 安装

把整个 `xhs-muse-studio/` 文件夹放入宿主的 Skill 搜索目录。在支持项目级 `.agents/skills` 的环境中，可放到 `.agents/skills/xhs-muse-studio/`。安装时保留 `references/`、`scripts/` 和 `assets/` 的目录结构，再按宿主的加载方式启用。

需要 Python 3.10 或更新版本。在 Skill 目录里安装图片处理依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

macOS 和 Linux 的虚拟环境解释器为 `.venv/bin/python`。下文的 `python` 指运行此环境的解释器。把商品链接、笔记链接或完整分享文案贴进对话即可发起采集。首次启用前安装[链接采集依赖](xhs-muse-studio/references/capture-link.md)。

## 在对话里用

> 按 xhs-muse-studio 口令 1A 开一组盲盒。人物 Ref 1 用我上传的图，室内真实背景，随机性感穿搭，服装图的发型。选出衣服和场景先给我确认。

Skill 按原有的四维参图顺序生成 3:4 图文。默认把成片、文案和质检结果放在工作区 `queue/01_review/`。实际调用的图像工具取决于宿主会话。需要在别处出图时先导出参图和提示词，再把成片导回本地审核包。

## 离线演练

在 Skill 目录执行以下命令，演练工作区应与正式素材库分开。

```powershell
python scripts/studio.py --workspace "<演练工作区>" init --demo
python scripts/studio.py --workspace "<演练工作区>" plan-shoot --character demo-character --outfit random --outfit-style "性感" --bg random --bg-category "室内" --poses-per-bg 3
```

将输出中的 `plan_id` 交给 `confirm-plan` 和 `new --plan`。工作区的 `examples/finished/` 提供三张示意成片及示例文案，可按 [生图流程](xhs-muse-studio/references/image-generation.md) 走完导入、后处理、质检、文案和审核。正式拍摄按 [素材库说明](xhs-muse-studio/references/asset-library.md) 导入真实场景和自有参图。

## 其他对话入口

- 「按我的规则改标题」使用 [可编辑文案规则](xhs-muse-studio/references/copy-rules.md)。
- 「采集这几条淘宝和小红书链接」使用 [链接采集](xhs-muse-studio/references/capture-link.md)。
- 「把这张图存进人物素材库」或「导入这套 GitHub 素材」使用 [素材库导入](xhs-muse-studio/references/asset-library.md)。
- 「把这些参考图提成动作」使用 [动作提取](xhs-muse-studio/references/pose-extraction.md)。

用户素材、工作区、账号数据和原项目产物应留在本地。公开仓库的示例来源见 [ASSET_LICENSES.md](ASSET_LICENSES.md)。当前原项目无可继承的代码许可证，公开发行的许可证由仓库所有者确定。
