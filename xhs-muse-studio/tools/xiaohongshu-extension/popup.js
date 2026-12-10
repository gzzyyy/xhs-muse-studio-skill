const previewButton = document.querySelector("#preview-button");
const exportButton = document.querySelector("#export-button");
const preview = document.querySelector("#preview");
const statusMessage = document.querySelector("#status");
const images = document.querySelector("#images");
const imageOptions = document.querySelector("#image-options");
let note;

function showText(selector, text) {
  const element = document.querySelector(selector);
  element.textContent = text ?? "";
  element.hidden = !text;
}

function showPreview(item) {
  showText("#source-url", item.source_url);
  showText("#note-title", item.title);
  showText("#note-author", item.author);
  showText("#note-body", item.body);
  showText("#note-tags", item.hashtags.map((tag) => `#${tag}`).join("  "));
  imageOptions.replaceChildren(...item.images.map(({url}, index) => {
    const label = document.createElement("label");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = String(index);
    checkbox.checked = true;
    const link = document.createElement("span");
    link.textContent = url;
    label.append(checkbox, link);
    return label;
  }));
  images.hidden = item.images.length === 0;
  preview.hidden = false;
}

previewButton.addEventListener("click", async () => {
  note = undefined;
  preview.hidden = true;
  previewButton.disabled = true;
  showText("#status", "正在读取当前笔记…");

  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    const url = tab?.url ? new URL(tab.url) : null;
    const isOfficialSite = url && /^https:\/\/(?:www\.)?xiaohongshu\.com$/i.test(url.origin);
    const isNotePath = url && /^\/(?:explore|discovery\/item)\/[a-f\d]{24}\/?$/i.test(url.pathname);
    if (!isOfficialSite || !isNotePath || !Number.isInteger(tab?.id)) {
      showText("#status", "请先在当前标签页打开一条公开的小红书笔记详情。");
      return;
    }

    const [injection] = await chrome.scripting.executeScript({
      target: {tabId: tab.id},
      func: extractCurrentNote,
      args: [url.pathname]
    });
    const result = injection?.result;
    if (!result?.item) {
      const messages = {
        restricted: "页面显示登录、权限或安全验证提示，已停止读取。",
        unsupported: "当前标签页已切换。请打开笔记详情后重新预览。",
        missing: "未识别到可读取的笔记内容。可在笔记加载完成后重新预览。"
      };
      showText("#status", messages[result?.error] ?? "无法读取当前标签页。");
      return;
    }

    note = result.item;
    showPreview(note);
    statusMessage.hidden = true;
  } catch {
    showText("#status", "无法读取当前标签页。请在笔记详情页重新打开扩展。");
  } finally {
    previewButton.disabled = false;
  }
});

exportButton.addEventListener("click", () => {
  if (!note) return;
  const selected = imageOptions.querySelectorAll("input:checked");
  const manifest = {
    schema_version: 1,
    source: "xiaohongshu",
    items: [{...note, images: Array.from(selected, (checkbox) => note.images[Number(checkbox.value)])}]
  };
  const file = new Blob([`${JSON.stringify(manifest, null, 2)}\n`], {type: "application/json"});
  const fileUrl = URL.createObjectURL(file);
  const download = document.createElement("a");
  download.href = fileUrl;
  download.download = `xiaohongshu-${note.note_id}.json`;
  download.click();
  window.setTimeout(() => URL.revokeObjectURL(fileUrl), 1000);
});
