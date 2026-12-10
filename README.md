# xhs-muse-studio Skill

用于小红书静态图文的 Agent Skill。它把人物、服装、场景、动作四维参图串到同一条流程，支持盲盒选材、淘宝与小红书链接采集、图片入库、可编辑文案和本地审核。

- [安装](#1-安装)
- [建立素材工作区](#2-建立素材工作区)
- [添加自己的素材](#3-添加自己的素材)
- [从链接采集素材](#4-从链接采集素材)
- [发起一组拍摄](#5-发起一组拍摄)
- [导入成片和生成文案](#6-导入成片和生成文案)
- [在 GitHub 维护素材](#7-在-github-维护素材)
- [常见问题](#8-常见问题)

## 1. 安装

准备 Python 3.10 或更新版本。素材处理和自动质检可在 CPU 上运行。在对话中完成生图还需要宿主提供能接收参考图的图像生成工具。只有使用网页采集时才需额外安装 Playwright 和浏览器。

下载仓库 ZIP 并解压，或者执行下面的命令。

```powershell
git clone https://github.com/gzzyyy/xhs-muse-studio-skill.git
cd xhs-muse-studio-skill/xhs-muse-studio
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python scripts/studio.py --help
```

macOS 和 Linux 使用 `source .venv/bin/activate`。Windows 如果终端限制激活脚本，可将以下命令中的 `python` 换成 `.\.venv\Scripts\python.exe`。后续示例均从包含 `SKILL.md` 和 `scripts/` 的目录执行。

在支持项目级 `.agents/skills/` 的宿主中，把完整的 `xhs-muse-studio/` 目录放到 `.agents/skills/xhs-muse-studio/`。保留 `SKILL.md`、`references/`、`scripts/`、`assets/` 和 `tools/` 的目录结构，再打开或重新加载对应项目。也可以完全通过命令行使用本地流程。

## 2. 建立素材工作区

选一个独立目录，后续每条命令通过 `--workspace` 指向同一个目录。以下示例用相对路径 `../my-xhs-workspace`，也可以替换为你自己的绝对路径。

```powershell
python scripts/studio.py --workspace "../my-xhs-workspace" init --starter
```

`--starter` 安装本仓库内置的 **325 张服装图、124 张场景图、141 张动作缩略图和 1 张虚构示例人物图**，同时安装对应的索引。动作缩略图可以直接参与选材。场景索引保留原照、修补空镜和合成视角的来源类型。使用 `--bg-source photo` 可按照片类筛选，照片类也包括修补空镜。

如果只想用最小示例走通流程，在另外一个工作区执行 `init --demo`，里面还带有可用于演练的三张示意成片和文案。计划完全使用自己的素材时，执行 `init` 即可。已有工作区里的索引若与内置版不同，初始化会提示冲突。使用新目录安装内置版，再按第 3 节入库。

| 工作区中的目录 | 用途 |
| --- | --- |
| `assets/refs/characters/` | 人物 Ref 1 和人物索引 |
| `assets/refs/wardrobe/` | 服装图和商品分组索引 |
| `assets/refs/real_backgrounds/` | 场景图及光线、景别、支点索引 |
| `assets/refs/pose_library/`、`data/pose_thumbs/` | 动作索引和缩略图 |
| `notes/` | 导入的小红书笔记和商品 |
| `data/plans/` | 待确认或已确认的拍摄计划 |
| `queue/01_review/` | 成片、参图、提示词、文案和质检 |

## 3. 添加自己的素材

### 从对话附件入库

上传图片并说明目标库，例如「把这张图存进人物库，标题叫窗边人物」或「把这三张存进场景库，都是室内阴天窗光，景别最多半身，可以靠椅」。Skill 会用附件路径执行导入，保存图片并更新 `index.json`。同一图片重复提交会按内容去重。只在本次拍摄使用的图片可直接作为参图。

### 从单个文件或目录入库

```powershell
python scripts/studio.py --workspace "../my-xhs-workspace" import-assets character "portrait.jpg" --title "人物 A"
python scripts/studio.py --workspace "../my-xhs-workspace" import-assets wardrobe "./fashion" --category "连衣裙"
python scripts/studio.py --workspace "../my-xhs-workspace" import-assets background "room.jpg" --category "室内" --lighting overcast --max-framing half --anchors "chair_seat,wall"
python scripts/studio.py --workspace "../my-xhs-workspace" import-assets pose "./pose-photos"
```

路径相对于运行命令时的目录，也可传绝对路径。一次目录导入适合处理用途与参数相同的一批照片。背景的光线、景别和支点用实际可见条件填写。需要额外提供同一场景的光线原照时，可增加 `--lighting-reference "light.jpg"`。

新增动作先进入待标注状态。可将命令输出中的缩略图和批次清单交给 Skill 视觉标注，然后用 `pose-upsert` 将标注写回索引。 [动作标注格式](xhs-muse-studio/references/pose-extraction.md)

### 导入 GitHub 仓库或压缩包

```powershell
python scripts/studio.py --workspace "../my-xhs-workspace" import-pack "https://github.com/gzzyyy/xhs-muse-studio-assets" --subdir assets/refs
python scripts/studio.py --workspace "../my-xhs-workspace" import-pack "./my-assets.zip"
python scripts/studio.py --workspace "../my-xhs-workspace" import-pack "./my-assets.tar.gz" --subdir images --kind wardrobe --category "上衣"
```

GitHub 地址使用公开仓库首页。可用 `--ref` 指定分支、标签或提交。目录名为 `characters/`、`wardrobe/`、`real_backgrounds/`、`pose_library/` 时可自动识别，其他结构用 `--subdir` 和 `--kind` 指定。该命令会为图片生成本地索引，保留配套标注的内置库请使用 `init --starter`。

入库后可用以下命令检查。

```powershell
python scripts/studio.py --workspace "../my-xhs-workspace" wardrobe-list --category "连衣裙"
python scripts/studio.py --workspace "../my-xhs-workspace" bg-list --category "室内" --limit 10
python scripts/studio.py --workspace "../my-xhs-workspace" pose-stats
```

更多素材目录、文件格式和参数见 [素材库说明](xhs-muse-studio/references/asset-library.md)。

## 4. 从链接采集素材

首次使用采集时安装浏览器依赖。可以使用本机的 Edge、Chrome，或安装 Playwright 的 Chromium。

```powershell
python -m pip install -r requirements-capture.txt
python -m playwright install chromium
python scripts/studio.py --workspace "../my-xhs-workspace" capture-link "<商品或笔记的分享链接>"
```

也可直接把小红书笔记、商品短链、淘宝商品或整段分享文案发到对话。公开页可直接采集。多条分享文案可放在 UTF-8 文件中，通过 `--from-file shares.txt` 批量处理。需要先检查采集清单时加 `--links-only`。默认模式把淘宝商品图入服装库，小红书笔记和商品记录存到 `notes/`。

平台要求登录时，运行第一条命令并在弹出的浏览器里完成登录。保持浏览器打开，回终端按 Enter 保存会话，然后运行第二条命令。小红书将 `taobao` 改为 `xiaohongshu`。

```powershell
python scripts/studio.py capture-login taobao --save-session
python scripts/studio.py --workspace "../my-xhs-workspace" capture-link --use-session "<分享链接>"
```

登录会话文件默认保存在用户主目录 `~/.xhs-muse-studio/sessions/`，只在本机复用。可见浏览器模式、指定会话文件和两种浏览器扩展见 [链接采集说明](xhs-muse-studio/references/capture-link.md)。

## 5. 发起一组拍摄

在对话里可直接使用口令 1A。

> 按 xhs-muse-studio 口令 1A 开一组室内盲盒连拍。人物 Ref 1 用我上传的图，随机挑服装和场景，同一个场景 3 个动作，发型沿用服装参考图。先给我看选材，等我确认后再出图。

用内置人物和素材从命令行开始时，运行以下命令。

```powershell
python scripts/studio.py --workspace "../my-xhs-workspace" plan-shoot --character starter-character --outfit random --bg random --bg-category "室内" --bg-count 1 --poses-per-bg 3
```

从 `plan-shoot` 的输出复制 `plan_id`，查看人物、服装、场景和动作组合。选材确认后执行下面两步，并记下 `new` 输出的 `exp_id`。

```powershell
python scripts/studio.py --workspace "../my-xhs-workspace" confirm-plan "<plan_id>"
python scripts/studio.py --workspace "../my-xhs-workspace" new --plan "<plan_id>"
```

实际生图用建包得到的参图顺序和英文提示词。首图检查脸、发型、服装和光影，后续动作以首图追加为连续性参考。默认输出 3:4 竖图。宿主没有图像工具时，可以把参图和提示词带到外部出图，再按第 6 节导回。 [口令手册](xhs-muse-studio/references/PROMPT_COMMANDS.md) · [生图流程](xhs-muse-studio/references/image-generation.md)

## 6. 导入成片和生成文案

逐张登记成片。示例用了三张图片，并为每张保存实际使用的提示词。背影图在对应命令上加 `--back-view`。

```powershell
python scripts/studio.py --workspace "../my-xhs-workspace" add-slide "<exp_id>" slide_01.png "./final/01.png" --prompt-file "./prompts/01.txt"
python scripts/studio.py --workspace "../my-xhs-workspace" add-slide "<exp_id>" slide_02.png "./final/02.png" --prompt-file "./prompts/02.txt"
python scripts/studio.py --workspace "../my-xhs-workspace" add-slide "<exp_id>" slide_03.png "./final/03.png" --prompt-file "./prompts/03.txt"
python scripts/studio.py --workspace "../my-xhs-workspace" post-photo "<exp_id>" --preset subtle
python scripts/studio.py --workspace "../my-xhs-workspace" auto-qa "<exp_id>"
python scripts/studio.py --workspace "../my-xhs-workspace" save-copy "<exp_id>" "./copy.json"
python scripts/studio.py --workspace "../my-xhs-workspace" finalize "<exp_id>"
```

让 Skill 根据实际成片写文案，并生成 `save-copy` 接受的 `copy.json`。通常包含三个标题候选、选中标题、正文、话题和 AI 生成声明。把 [默认文案规则](xhs-muse-studio/references/copy-rules.md) 复制为工作区根目录的 `copy-rules.md`，即可改写口吻、禁用词和话题范围。需要调整机器校验的字数时，可按同一文档创建 `copy-limits.json`。

处理完后，到工作区 `queue/01_review/` 找本次成片和质检结果。换图或重新后处理后，再跑一次 `auto-qa`，让质检与当前成片对应。

## 7. 在 GitHub 维护素材

个人素材可先按第 3 节导入自己的工作区。需要与团队分享时，可以把筛选过的素材放到私有素材仓库和团队工作区。公开共享时只上传可以公开使用的图片，把会话、账号字段和本机绝对路径从导出副本里清理掉。

按下列目录与索引一起提交，接收方就能按原有分类找到图片。

```text
xhs-muse-studio/assets/starter-library/
├── assets/refs/
│   ├── characters/index.json
│   ├── wardrobe/index.json
│   ├── real_backgrounds/index.json
│   └── pose_library/index.json
└── data/pose_thumbs/
```

1. 在自己的工作区使用 `import-assets` 加图，让脚本生成或更新对应索引。场景补齐光线、景别和支点，动作完成标注。
2. 建立一个用于发布的副本，只选需要共享的图片。图片和索引用相对路径一起复制。动作要保留 `data/pose_thumbs/`，背景的额外光线参图也要与索引同时迁移。
3. 在自己的 GitHub 仓库或 fork 上创建分支。将发布副本放到上面的路径，提交图片和索引。只改某一类素材时，可只提交该类目录及其依赖，并保留其他素材。
4. 在新工作区运行 `init --starter`，然后用 `wardrobe-list`、`bg-list`、`pose-stats` 和一次 `plan-shoot` 核对。核对成功后推送分支并合并，接收方即可下载仓库更新后的素材。

也可以单建一个素材仓库，按 `assets/refs/` 放置图片，给对方仓库链接或 ZIP，由对方使用 `import-pack`。示例和入门素材来源见 [素材来源说明](ASSET_LICENSES.md)。

## 8. 常见问题

- **找不到人物。** 使用本人工作区已导入的人物名称、素材路径，或在 `init --starter` 后使用 `starter-character`。最小演练库用 `demo-character`。
- **只看到很少的动作。** 场景的物理支点和最大景别会过滤动作。检查背景的 `--anchors`、`--max-framing`，并确认自导动作已完成标注。
- **浏览器打不开。** 检查 Playwright 和浏览器是否已安装。遇到登录或会话失效时，重新生成本机会话再跑。
- **仓库有图却没有导入记录。** 检查 `--subdir` 与 `--kind`。想完整复用本仓库附带索引时，用 `init --starter` 初始化新工作区。
- **自动质检完成后还能换图吗。** 可以。换图后重新执行质检再归档。
