// Chrome injects this function by value, so its helpers must stay inside it.
function extractCurrentNote(expectedPath, {includePagePreviews = false} = {}) {
  const officialOrigin = /^https:\/\/(?:www\.)?xiaohongshu\.com$/i;
  const notePath = /^\/(?:explore|discovery\/item)\/([a-f\d]{24})\/?$/i;
  const match = location.pathname.match(notePath);
  if (!officialOrigin.test(location.origin) || !match || location.pathname !== expectedPath) {
    return {error: "unsupported"};
  }

  function isRendered(element) {
    if (!element || element.closest("[hidden], [inert]") || element.getClientRects().length === 0) {
      return false;
    }
    if (element.checkVisibility) {
      return element.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
    }
    const style = getComputedStyle(element);
    return style.visibility === "visible" && style.opacity !== "0";
  }

  function firstRendered(root, selectors) {
    for (const selector of selectors) {
      const candidates = root.querySelectorAll(selector);
      const visible = Array.from(candidates).find((candidate) => (
        isRendered(candidate) && !candidate.closest('[aria-hidden="true"]')
      ));
      if (visible) return visible;
    }
    return null;
  }

  function textOf(element) {
    return (element?.innerText ?? "").trim();
  }

  const accessGate = [
    ".login-container", ".login-modal", ".login-dialog", ".login-mask",
    ".captcha-container", ".security-captcha", ".verify-container", ".verify-modal",
    '[data-testid="login-modal"]', '[data-testid="security-verification"]',
    'iframe[src*="captcha" i]', 'iframe[src*="/verify" i]'
  ].join(", ");
  const restrictedText = /^(?:请(?:先)?登录|登录后(?:查看|继续)|登录查看|请(?:先)?完成(?:安全)?验证|安全验证|访问受限|当前(?:笔记|内容).*(?:不可见|无法浏览|无法访问)|(?:(?:该|此)笔记|笔记).*(?:仅作者可见|仅自己可见|已删除|不可见|无法浏览|无法访问|暂时无法查看)|笔记不存在)/u;
  const accessMessages = document.querySelectorAll('[role="alert"], [role="dialog"], .error-message, .not-found');
  const blocked = Array.from(document.querySelectorAll(accessGate)).some(isRendered)
    || Array.from(accessMessages).some((element) => {
      if (!isRendered(element)) return false;
      const heading = firstRendered(element, ["h1", "h2", "h3", '[role="heading"]', ".title", ".message"]);
      const status = heading || (element.matches('[role="dialog"]') ? null : element);
      return restrictedText.test(textOf(status));
    });
  if (blocked) return {error: "restricted"};

  const note = firstRendered(document, [
    "#noteContainer", ".note-detail-mask .note-container", ".note-container",
    '[data-testid="note-detail"]', ".note-detail"
  ]);
  if (!note) return {error: "missing"};

  const content = firstRendered(note, [".note-content", '[data-testid="note-content"]']);
  const titleElement = firstRendered(note, ["#detail-title", '[data-testid="note-title"]'])
    || (content && firstRendered(content, [".title", "h1"]));
  const bodyElement = firstRendered(note, ["#detail-desc", '[data-testid="note-body"]'])
    || (content && firstRendered(content, [".note-desc", ".desc"]));
  const title = textOf(titleElement);
  const body = textOf(bodyElement);
  if (restrictedText.test(title) || restrictedText.test(body)) return {error: "restricted"};

  const author = textOf(firstRendered(note, [
    ".author-container .username", ".author-wrapper .username", ".author-container .name",
    '[data-testid="note-author"]', ".author .username"
  ]));
  const tags = new Set();
  const tagArea = content || bodyElement;
  for (const tag of tagArea?.querySelectorAll('a.tag, [id="hash-tag"], [data-testid="note-hashtag"]') ?? []) {
    if (!isRendered(tag) || tag.closest('[aria-hidden="true"]')) continue;
    const label = textOf(tag).replace(/^#+\s*|\s*(?:\[(?:话题|話題)\])?#?$/gu, "");
    if (label) tags.add(label);
  }
  for (const [, label] of body.matchAll(/#([\p{L}\p{N}_]+)/gu)) {
    if (![...tags].some((tag) => tag.split(/\s/u)[0] === label)) {
      tags.add(label);
    }
  }

  function publicImageUrl(value) {
    try {
      const url = new URL(value, location.origin);
      const mediaHost = /(?:^|\.)(?:xhscdn\.com|xhsimg\.com)$/i;
      if (url.protocol !== "https:" || !mediaHost.test(url.hostname) || url.port || url.username || url.password) {
        return null;
      }
      for (const name of url.searchParams.keys()) {
        if (/token|auth|secret|signature|credential|session|api[-_]?key|ticket|^(?:sign|sig|expires|policy|key)$|^x-(?:amz|oss|goog)-/i.test(name)) {
          return null;
        }
      }
      url.search = "";
      url.hash = "";
      return url.href;
    } catch {
      return null;
    }
  }

  const gallery = firstRendered(note, [
    ".media-container", ".note-slider", ".note-image-container", '[data-testid="note-gallery"]'
  ]);
  const imageUrls = new Set();
  if (gallery) {
    const bounds = gallery.getBoundingClientRect();
    const visibleLeft = Math.max(0, bounds.left);
    const visibleTop = Math.max(0, bounds.top);
    const visibleRight = Math.min(window.innerWidth, bounds.right);
    const visibleBottom = Math.min(window.innerHeight, bounds.bottom);
    for (const image of gallery.querySelectorAll("img")) {
      if (!isRendered(image) || image.closest('[aria-hidden="true"]')) continue;
      const rect = image.getBoundingClientRect();
      const visible = rect.width > 0 && rect.height > 0 && rect.right > visibleLeft
        && rect.bottom > visibleTop && rect.left < visibleRight && rect.top < visibleBottom;
      if (!visible) continue;
      const url = publicImageUrl(image.currentSrc || image.getAttribute("src"));
      if (url) imageUrls.add(url);
    }
    if (includePagePreviews && (title || body)) {
      // Public previews cover galleries that render without ordinary img elements.
      for (const preview of document.querySelectorAll('meta[property="og:image"], meta[property="og:image:secure_url"]')) {
        const url = publicImageUrl(preview.content);
        if (url) imageUrls.add(url);
        if (imageUrls.size >= 8) break;
      }
    }
  }

  const images = Array.from(imageUrls, (url) => ({url, kind: "note"}));
  if (!title && !body && tags.size === 0 && images.length === 0) return {error: "missing"};

  const noteId = match[1].toLowerCase();
  return {item: {
    source_url: `https://www.xiaohongshu.com/explore/${noteId}`,
    note_id: noteId,
    title,
    body,
    hashtags: Array.from(tags),
    ...(author ? {author} : {}),
    images
  }};
}
