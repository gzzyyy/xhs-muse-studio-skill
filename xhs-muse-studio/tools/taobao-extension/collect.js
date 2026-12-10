// Kept self-contained because chrome.scripting serializes the function without its imports.
export function inspectProductPage({ checkUrl, expectedUrl } = {}) {
  const isHost = (hostname, domain) => hostname === domain || hostname.endsWith(`.${domain}`);
  let page;
  try {
    page = new URL(checkUrl ?? location.href);
  } catch {
    return { error: "unsupported-page" };
  }

  const is1688 = isHost(page.hostname, "1688.com");
  const isTaobao = isHost(page.hostname, "taobao.com");
  const isTmall = ["tmall.com", "tmall.hk"].some((domain) => isHost(page.hostname, domain));
  let productId;
  if (is1688) {
    productId = page.pathname.match(/^\/offer\/(\d{1,32})\.html$/i)?.[1];
  } else if ((isTaobao || isTmall) && /^\/(?:(?:hk\/)?item|awp\/core\/detail)\.htm$/i.test(page.pathname)) {
    const ids = page.searchParams.getAll("id");
    if (ids.length === 1 && /^\d{1,32}$/.test(ids[0])) productId = ids[0];
  }
  if (!productId || page.protocol !== "https:" || page.username || page.password || page.port) {
    return { error: "unsupported-page" };
  }

  const sourceUrl = `${page.origin}${page.pathname}${is1688 ? "" : `?id=${productId}`}`;
  if (checkUrl !== undefined) return { sourceUrl };
  if (expectedUrl && sourceUrl !== expectedUrl) return { error: "page-changed" };

  const excluded = [
    "[hidden]", '[aria-hidden="true"]', "footer", "#J_Reviews", ".tb-r-reviews",
    '[id*="recommend" i]', '[class*="recommend" i]', '[class*="relateditem" i]',
    '[id^="review" i]', '[class^="review" i]', '[class*=" review" i]',
    '[class*="-review" i]', '[class*="Review"]', '[class*="comment" i]', '[class*="buyerShow" i]',
  ].join(", ");
  const isRendered = (node) => !node.closest(excluded)
    && node.getClientRects().length > 0
    && getComputedStyle(node).visibility === "visible";
  const cleanText = (value) => value.replace(/[\s\u200b]+/g, " ").trim();
  function firstVisibleText(selectors) {
    for (const selector of selectors) {
      for (const node of document.querySelectorAll(selector)) {
        if (!isRendered(node)) continue;
        const text = cleanText(node.innerText || "");
        if (text) return text;
      }
    }
    return "";
  }

  const title = firstVisibleText([
    'h1[class*="mainTitle" i]', '[class*="ItemTitle--mainTitle" i]',
    '[class*="ItemHeader--mainTitle" i]', '[class*="mainTitle" i]',
    ".tb-main-title", ".tb-detail-hd h1", ".title-text", "#mod-detail-title h1", "h1",
  ]) || cleanText(document.title).replace(/\s*[-_–|]\s*(淘宝网|tmall\.com天猫|天猫|阿里巴巴|1688).*$/i, "");
  if (!title || /^(?:请先?登录|淘宝(?:网)?登录|天猫登录|用户登录|安全验证|访问受限|商品已下架|页面不存在)/.test(title)) {
    return { error: "missing-title" };
  }

  const shop = firstVisibleText([
    '[class*="ShopHeader--title" i]', '[class*="shopName" i]', ".tb-shop-name",
    ".slogo-shopname", ".company-name", ".seller-name",
  ]);
  const breadcrumbs = document.querySelectorAll('[class*="breadcrumb" i] a, .crumbs a, .tb-crumbs a');
  const categories = Array.from(breadcrumbs)
    .filter(isRendered)
    .map((node) => cleanText(node.innerText || ""))
    .filter((name) => name && name !== title && !/^(首页|淘宝网?|天猫|1688|全部|所有分类)$/.test(name));
  const category = categories.at(-1);

  const groups = {
    main: [
      "#J_UlThumb", "#J_ImgBooth", "#J_ThumbView", "#detail-gallery", "#mod-detail-gallery",
      ".tb-booth", ".tb-gallery", ".image-gallery", ".offer-gallery", ".mod-detail-gallery",
      '[class*="PicGallery" i]', '[class*="MainPic" i]', '[class*="ImageGallery" i]',
      '[class*="TopGallery" i]', '[class*="ThumbnailList" i]', '[class*="mainImage" i]',
      '[class*="od-gallery" i]',
    ].join(", "),
    sku: [
      ".J_TSaleProp", ".J_Prop", ".tb-prop", ".tb-sku", '[class*="SkuContent" i]',
      '[class*="skuItem" i]', '[class*="skuProp" i]', '[class*="skuPic" i]',
      '[class*="PropItem" i]',
    ].join(", "),
    detail: [
      "#J_DivItemDesc", "#description", "#detail-description", "#desc-lazyload-container",
      "#mod-detail-description", ".item-desc", '[class*="Description--" i]',
      '[class*="DetailDesc" i]', '[class*="ContentDetail" i]', '[class*="ItemDesc" i]',
      '[class*="DetailImg" i]',
    ].join(", "),
  };

  const cdnDomains = ["alicdn.com", "tbcdn.cn", "taobaocdn.com"];
  const credentials = /^(?:auth[-_]?key|(?:access[-_]?)?token|authorization|cookie|signature|sig|expires|ossaccesskeyid|access[-_]?key(?:id)?|x-oss-(?!process$)|x-amz-)/i;
  function publicImageUrl(raw) {
    if (!raw || !raw.trim()) return "";
    let url;
    try {
      url = new URL(raw.trim(), page.origin);
    } catch {
      return "";
    }
    if (url.protocol !== "https:" || url.username || url.password || url.port
      || !cdnDomains.some((domain) => isHost(url.hostname, domain))
      || Array.from(url.searchParams.keys()).some((key) => credentials.test(key))) {
      return "";
    }
    const filename = url.pathname.split("/").at(-1);
    if (!/\.(?:jpe?g|png|webp|avif)(?:_\d+x\d+[a-z0-9]*)?$/i.test(filename)
      || /(?:^|[_.-])(?:avatar|favicon|logo|sprite|placeholder|spacer|wangwang)(?:[_.-]|$)/i.test(filename)) {
      return "";
    }
    return `${url.origin}${url.pathname}`;
  }

  const images = new Map();
  function addImage(kind, urls) {
    const url = urls.map(publicImageUrl).find(Boolean);
    if (url && !images.has(url)) images.set(url, { url, kind });
  }

  for (const [kind, selectors] of Object.entries(groups)) {
    const nodes = document.querySelectorAll(`:is(${selectors}) img, img:is(${selectors})`);
    for (const node of nodes) {
      if (!isRendered(node)) continue;
      if (kind === "detail" && node.closest(`${groups.main}, ${groups.sku}`)) continue;
      if (kind === "main" && node.closest(groups.sku)) continue;
      addImage(kind, [
        node.getAttribute("data-ks-lazyload"), node.getAttribute("data-src"),
        node.getAttribute("data-original"), node.getAttribute("data-lazy-src"),
        node.currentSrc, node.getAttribute("src"),
      ]);
    }

    if (kind === "sku") {
      const options = document.querySelectorAll(
        `:is(${selectors}) :is(button, li, [role="button"], [class*="valueItem" i], [style*="background"]), [class*="skuPic" i]`,
      );
      for (const option of options) {
        if (!isRendered(option)) continue;
        const background = getComputedStyle(option).backgroundImage;
        const match = background.match(/^url\(["']?([^"')]+)["']?\)$/i);
        if (match) addImage("sku", [match[1]]);
      }
    }
  }

  return {
    item: {
      source_url: sourceUrl,
      title,
      product_id: productId,
      ...(shop ? { shop } : {}),
      ...(category ? { category } : {}),
      images: Array.from(images.values()),
    },
  };
}
