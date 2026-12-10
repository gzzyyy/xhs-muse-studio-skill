# 导入淘宝、天猫与 1688 商品图片

收到商品链接或分享文案时，先走 [链接采集](capture-link.md)。需要在已打开的浏览器页手动选择图片时，使用下面的扩展。

## 安装扩展

1. 将本仓库下载到本地并解压。扩展目录是 `xhs-muse-studio/tools/taobao-extension`，目录里应直接包含 `manifest.json`。
2. 在桌面 Chrome 地址栏输入 `chrome://extensions`，或在 Edge 地址栏输入 `edge://extensions`。
3. 开启「开发者模式」，选择「加载已解压的扩展程序」，选中 `taobao-extension` 目录。[Chrome 本地加载指南](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world#load-unpacked) · [Edge 本地加载指南](https://learn.microsoft.com/en-us/microsoft-edge/extensions/getting-started/extension-sideloading)

## 预览并导出

1. 在浏览器中打开一个具体商品的详情页，等待商品标题与图片显示。要选择详情图时，先手动滚动到详情区，等图片加载。
2. 打开扩展「小红书工作室 · 商品图导入」，点击「预览当前页」。
3. 核对商品标题和来源，勾选所需主图、规格图或详情图，点击「导出所选图片的清单」。在浏览器的下载记录里找到 `xhs-muse-studio-taobao-商品编号.json`。

每次导出对应一个商品，清单包含商品页地址、商品名称，以及选中的图片链接。扩展从当前商品页已呈现的内容提取信息。弹窗从受支持的公共商品图 CDN 加载匿名缩略图。站点的页面布局和图片访问限制可能影响识别或预览，可以改用本地图片导入。

## 导入工作区

从包含 `scripts/studio.py` 的 Skill 目录运行命令。首次使用时，在 Python 3.10 或以上版本中运行 `python -m pip install -r requirements.txt` 安装依赖。将示例里的工作区和清单路径替换为实际路径。导入时会创建尚不存在的工作区。

### 允许从公共 CDN 下载图片

扩展导出的清单含图片链接。需要 CLI 下载这些图片时，明确加入 `--download`。

~~~powershell
python scripts/studio.py --workspace "./studio-workspace" taobao-import "./import/product.json" --download
~~~

### 使用已有的本地图片

可以跳过扩展，手动创建清单。把已有商品图放在清单旁的 `images` 目录，并在清单中使用相对于清单的路径。下例应保存为 `import/product.json`，图片应放在 `import/images/top.jpg`。

~~~json
{
  "schema_version": 1,
  "source": "taobao",
  "items": [
    {
      "source_url": "https://item.taobao.com/item.htm?id=12345",
      "title": "示例针织上衣",
      "product_id": "12345",
      "images": [
        { "path": "images/top.jpg", "kind": "main" }
      ]
    }
  ]
}
~~~

`shop` 和 `category` 可选。`kind` 可取 `main`（主图）、`sku`（规格图）或 `detail`（详情图）。使用本地图片时运行以下命令。

~~~powershell
python scripts/studio.py --workspace "./studio-workspace" taobao-import "./import/product.json"
~~~
