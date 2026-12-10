(async () => {
  const id = "65ae0d75000000000b02cafe";
  const item = {
    source_url: `https://www.xiaohongshu.com/explore/${id}`,
    note_id: id,
    title: "<可见的标题>",
    body: "示例正文",
    hashtags: ["自然光"],
    images: [
      {url: "https://sns-webpic.xhscdn.com/note/one.webp", kind: "note"},
      {url: "https://sns-webpic.xhscdn.com/note/two.webp", kind: "note"}
    ]
  };
  const previewButton = document.querySelector("#preview-button");
  const exportButton = document.querySelector("#export-button");
  const preview = document.querySelector("#preview");
  const report = document.querySelector("#report");
  let activeUrl = `${item.source_url}?xsec_token=fixture`;
  let requests = [];
  let exported;
  let downloadName;

  chrome.tabs = {query: async () => [{id: 42, url: activeUrl}]};
  chrome.scripting = {executeScript: async (request) => {
    requests.push(request);
    return [{result: {item}}];
  }};
  URL.createObjectURL = (blob) => {
    exported = blob;
    return "blob:fixture";
  };
  URL.revokeObjectURL = () => {};
  HTMLAnchorElement.prototype.click = function () {
    downloadName = this.download;
  };

  function same(actual, expected) {
    if (JSON.stringify(actual) !== JSON.stringify(expected)) {
      throw new Error(`预期 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
    }
  }

  try {
    same(preview.hidden, true);
    same(requests.length, 0);
    exportButton.click();
    same(exported, undefined);

    previewButton.click();
    await new Promise((resolve) => setTimeout(resolve));
    same(preview.hidden, false);
    same(requests.length, 1);
    same(requests[0].target, {tabId: 42});
    same(requests[0].args, [`/explore/${id}`]);
    same(document.querySelector("#note-title").textContent, item.title);
    same(exported, undefined);

    document.querySelectorAll("#image-options input")[0].checked = false;
    exportButton.click();
    same(downloadName, `xiaohongshu-${id}.json`);
    same(JSON.parse(await exported.text()), {
      schema_version: 1,
      source: "xiaohongshu",
      items: [{...item, images: [item.images[1]]}]
    });

    activeUrl = "https://www.xiaohongshu.com/message";
    previewButton.click();
    await new Promise((resolve) => setTimeout(resolve));
    same(preview.hidden, true);
    same(requests.length, 1);
    report.dataset.failures = "0";
  } catch (error) {
    report.dataset.failures = "1";
    report.textContent = error.message;
  }
})();
