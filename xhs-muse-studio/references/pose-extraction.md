# 动作参考提取

```powershell
python scripts/studio.py --workspace "<素材工作区>" pose-scan "<本地动作图目录>" --batch-size 10
python scripts/studio.py --workspace "<素材工作区>" pose-upsert "<标注.json>"
python scripts/studio.py --workspace "<素材工作区>" match-poses --max-framing half --anchors "chair_seat,wall" --lighting overcast --count 3
```

扫描生成缩略图和批次联系表。读取扫描输出，用视觉工具逐张识别，保留生成的 `pose_id`。标注是数组，每条至少提供英文姿势词及与筛选有关的字段。

```json
[
  {
    "pose_id": "pose_0001",
    "status": "analyzed",
    "summary_zh": "沙发侧坐，手轻放膝盖",
    "quality_score": 5,
    "environment": {"required_anchor": "chair_seat"},
    "lighting": {"type": "overcast"},
    "camera": {"framing": "half", "focal_feel": "2x_48mm"},
    "pose": {"base_posture": "seated", "pose_category": "cover_hero"},
    "expression_gaze": {"gaze_target": "direct_camera"},
    "style": {"primary_style": "elegant_feminine"},
    "pose_prompt_en": "Sit diagonally with one hand resting on your knee. Frame at eye level from the waist up."
  }
]
```

只提取构图、景别、动作、视线与支点。姿势可以描述重心、相机高低、手脚接触和头部角度。给纯风景、纯物件和无用重复图标 `status: skipped`。正式选材时以场景允许的支点与景别为准，匹配数不足时换背景、补动作或与用户确认减少张数。
