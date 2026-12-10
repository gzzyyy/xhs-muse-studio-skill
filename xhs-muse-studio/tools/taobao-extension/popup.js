import { inspectProductPage } from "./collect.js";

const previewButton = document.getElementById("preview");
const exportButton = document.getElementById("export");
const selectAllButton = document.getElementById("select-all");
const clearButton = document.getElementById("clear");
const status = document.getElementById("status");
const product = document.getElementById("product");
const selection = document.getElementById("selection");
const count = document.getElementById("count");
const imageList = document.getElementById("images");

const groupNames = { main: "主图", sku: "规格图", detail: "详情图" };
const previewErrors = {
  "unsupported-page": "请切换到淘宝、天猫或 1688 的具体商品详情页。",
  "page-changed": "当前页已切换。打开目标商品详情页后再预览。",
  "missing-title": "未识别到商品标题。请确认商品详情已正常显示，再预览。",
};

let currentItem = null;
let choices = [];

function updateSelection() {
  const selected = choices.filter(({ checkbox }) => checkbox.checked).length;
  count.textContent = "已选 " + selected + " / " + choices.length + " 张";
  exportButton.disabled = selected === 0;
  clearButton.disabled = selected === 0;
  selectAllButton.disabled = selected === choices.length;
}

function createImageChoice(image, labelText) {
  const tile = document.createElement("label");
  tile.className = "image-choice";
  tile.title = image.url;

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.setAttribute("aria-label", labelText);

  const thumbnail = document.createElement("img");
  thumbnail.alt = "";
  thumbnail.loading = "lazy";
  thumbnail.decoding = "async";
  thumbnail.crossOrigin = "anonymous";
  thumbnail.referrerPolicy = "no-referrer";
  thumbnail.addEventListener("error", () => {
    const fallback = document.createElement("span");
    fallback.className = "image-unavailable";
    fallback.textContent = "缩略图不可用";
    thumbnail.replaceWith(fallback);
  }, { once: true });
  thumbnail.src = image.url;
  tile.append(checkbox, thumbnail);

  choices.push({ checkbox, image });
  return tile;
}

function renderProduct(item) {
  document.getElementById("product-title").textContent = item.title;
  const meta = document.getElementById("product-meta");
  meta.textContent = [item.shop, item.category].filter(Boolean).join(" · ");
  meta.hidden = !meta.textContent;
  document.getElementById("source-url").textContent = item.source_url;

  for (const [kind, name] of Object.entries(groupNames)) {
    const images = item.images.filter((image) => image.kind === kind);
    if (images.length === 0) continue;

    const group = document.createElement("fieldset");
    const legend = document.createElement("legend");
    legend.textContent = name + " (" + images.length + ")";
    const grid = document.createElement("div");
    grid.className = "image-grid";
    images.forEach((image, index) => grid.append(createImageChoice(image, name + " " + (index + 1))));
    group.append(legend, grid);
    imageList.append(group);
  }

  product.hidden = false;
  selection.hidden = choices.length === 0;
  updateSelection();
  status.textContent = choices.length
    ? "核对商品与缩略图，勾选要导入的图片。"
    : "未找到可导出的商品图片。请在商品页展开规格或滚动至详情，等图片显示后重试。";
}

previewButton.addEventListener("click", async () => {
  previewButton.disabled = true;
  status.textContent = "正在预览当前商品页…";
  currentItem = null;
  choices = [];
  imageList.replaceChildren();
  product.hidden = true;
  updateSelection();

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const preflight = inspectProductPage({ checkUrl: tab?.url ?? "" });
    if (preflight.error || !Number.isInteger(tab?.id)) {
      status.textContent = previewErrors["unsupported-page"];
      return;
    }

    const [injection] = await chrome.scripting.executeScript({
      target: { tabId: tab.id, frameIds: [0] },
      world: "ISOLATED",
      func: inspectProductPage,
      args: [{ expectedUrl: preflight.sourceUrl }],
    });
    const result = injection?.result;
    if (!result?.item) {
      status.textContent = previewErrors[result?.error] || "未能读取商品。请尝试刷新商品页后重新预览。";
      return;
    }

    currentItem = result.item;
    renderProduct(currentItem);
  } catch {
    status.textContent = "浏览器未能读取此页。请确认商品页已打开，再关闭并重新打开扩展。";
  } finally {
    previewButton.disabled = false;
  }
});

imageList.addEventListener("change", updateSelection);
selectAllButton.addEventListener("click", () => {
  for (const { checkbox } of choices) checkbox.checked = true;
  updateSelection();
});
clearButton.addEventListener("click", () => {
  for (const { checkbox } of choices) checkbox.checked = false;
  updateSelection();
});

exportButton.addEventListener("click", () => {
  const images = choices.filter(({ checkbox }) => checkbox.checked).map(({ image }) => image);
  if (!currentItem || images.length === 0) return;

  const manifest = { schema_version: 1, source: "taobao", items: [{ ...currentItem, images }] };
  try {
    const blob = new Blob([JSON.stringify(manifest, null, 2) + "\n"], { type: "application/json" });
    const fileUrl = URL.createObjectURL(blob);
    const download = document.createElement("a");
    download.href = fileUrl;
    download.download = "xhs-muse-studio-taobao-" + currentItem.product_id + ".json";
    document.body.append(download);
    download.click();
    download.remove();
    setTimeout(() => URL.revokeObjectURL(fileUrl), 10_000);
    status.textContent = "已生成清单。请在浏览器下载记录中查看 JSON 文件。";
  } catch {
    status.textContent = "未能导出清单。请检查浏览器下载设置后重试。";
  }
});
