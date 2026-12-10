# 素材库

工作区保存 `assets/refs/characters`、`wardrobe`、`real_backgrounds`、`pose_library` 和可选的 `styles`、`props_scenes`。使用 `--workspace` 指向已有素材根目录。示例素材可以安装在单独的工作区演练。

默认在 `assets/starter-library/` 就地使用入门参图和索引。需要一份独立副本时，可运行 `python scripts/studio.py --workspace "<新工作区>" init --starter`，复制参图、索引和动作缩略图。

```powershell
python scripts/studio.py --workspace "<素材工作区>" init
python scripts/studio.py --workspace "<素材工作区>" import-assets character "<上传的人物照片.jpg>"
python scripts/studio.py --workspace "<素材工作区>" import-assets wardrobe "<服装图目录>" --category "连衣裙"
python scripts/studio.py --workspace "<素材工作区>" import-assets background "<场景图目录>" --category "室内" --source-type photo --lighting overcast --max-framing half --anchors "chair_seat,wall"
python scripts/studio.py --workspace "<素材工作区>" import-assets pose "<上传的动作参考.jpg>"
python scripts/studio.py --workspace "<素材工作区>" wardrobe-list --keyword "深蓝"
python scripts/studio.py --workspace "<素材工作区>" bg-list --category "室内" --limit 10
```

同一次场景导入填写的光线、支点和景别会应用到该批图片。不同机位的属性可以在 `real_backgrounds/index.json` 中逐项调整。可用 `--lighting-reference` 增加一张原照光线参考。人物和服装使用用户提供的图，示例与用户素材分别保存。

服装沿用商品和单图两层使用次数。确认选材只锁定当前方案，完整审核包生成后记一次使用。建包时复制实际参图到审核包的 `references/`，便于迁移。

`import-assets` 接受单张图片或目录。人物、服装和场景写入对应的 `index.json`，返回素材 ID 和保存路径。动作复制到工作区，生成缩略图和 `pose_library/index.json`，待标注后参与拍摄筛选。重复图片按内容去重。只用于当前 1A 的附件可以直接传给参图参数。

## 从 GitHub 或压缩包导入

```powershell
python scripts/studio.py --workspace '<素材工作区>' import-pack 'https://github.com/<所有者>/<仓库>' --ref '<标签或分支>' --subdir assets/refs
python scripts/studio.py --workspace '<素材工作区>' import-pack '<本地素材包.zip>'
python scripts/studio.py --workspace '<素材工作区>' import-pack '<本地素材包.tar.gz>' --subdir images --kind wardrobe --category 上衣
```

- `import-pack` 支持公开 GitHub 仓库、本地 ZIP、TAR、TAR.GZ 和已解压目录。省略 `--ref` 时使用仓库默认分支。`--subdir` 按解包后的项目目录填写。
- 按 `characters`、`wardrobe`、`real_backgrounds`、`pose_library` 等目录名或「人物」「服装」「场景」「动作」识别素材。目录名无法判断时，用 `--subdir` 选图，再用 `--kind character|wardrobe|background|pose` 指定素材库。服装和场景可通过 `--category` 指定分类。
- 导入使用当前 Skill 的索引，记录 GitHub 仓库或压缩包来源。外部索引里的光线、动作标注等字段需要按当前库结构另行迁移。旧版同结构的完整素材工作区可以整体复制，保留 `assets/refs` 和 `data/pose_thumbs`，再检查旧索引中的绝对路径。
- 压缩包只读取图片，导入后使用本地素材文件。选用允许你使用的素材，公开仓库的代码许可证和其中图片的授权可能分别列出。
