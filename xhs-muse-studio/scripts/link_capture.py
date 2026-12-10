"""Open a supported share link and collect the rendered page into a local manifest."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from time import monotonic
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DOMAINS = {
    "taobao": ("taobao.com", "tmall.com", "tmall.hk", "1688.com", "tb.cn"),
    "xiaohongshu": ("xiaohongshu.com", "xhslink.com"),
}
URL_PATTERN = re.compile(r"https://[^\s<>\[\]()「」【】，。、“”]+", re.I)
GOODS_ROUTE = re.compile(r"/goods-detail/([a-f0-9]{24})/?", re.I)
RESTRICTED_ROUTE = re.compile(r"(?:^|/)(?:login|website-login|verify|security-check)(?:[/.]|$)", re.I)
LOGIN_PAGES = {"taobao": "https://login.taobao.com/member/login.jhtml", "xiaohongshu": "https://www.xiaohongshu.com/explore"}
PROFILE = Path.home() / ".xhs-muse-studio" / "capture-browser"
SESSIONS = PROFILE.parent / "sessions"


def is_domain(host, domain):
    return host == domain or host.endswith("." + domain)


def platform_for(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("只接受平台公开的 HTTPS 分享链接。")
    for platform, domains in DOMAINS.items():
        if any(is_domain(host, domain) for domain in domains):
            return platform
    raise ValueError("链接不属于支持的淘宝、天猫、1688 或小红书域名。")


def validate_navigation(url, expected_platform):
    if platform_for(url) != expected_platform:
        raise ValueError("链接跳转到了其他平台。")
    parts = urlsplit(url)
    host = parts.hostname or ""
    params = ("xsec_token", "xsec_source") if expected_platform == "xiaohongshu" else ("id", "skuId", "tk")
    query = [(key, value) for key, value in parse_qsl(parts.query) if key in params]
    return urlunsplit(("https", host, parts.path or "/", urlencode(query), ""))


def parse_shares(text):
    results = {}
    for raw in URL_PATTERN.findall(text.replace("\\&", "&")):
        url = raw.rstrip(".,;:!?；：！？")
        try:
            platform = platform_for(url)
            clean = validate_navigation(url, platform)
        except ValueError:
            continue
        results.setdefault(clean, platform)
    if not results:
        raise ValueError("没有找到支持的商品或小红书分享链接。")
    return [(platform, url) for url, platform in results.items()]


def parse_share(text):
    links = parse_shares(text)
    if len(links) != 1:
        raise ValueError("该操作只接受一条链接。")
    return links[0]


XHS_GOODS_SCRIPT = r"""
(goodsId) => {
  const sourceUrl = "https://www.xiaohongshu.com/goods-detail/" + goodsId;
  if (!/^https:\/\/(?:www\.)?xiaohongshu\.com$/i.test(location.origin) ||
      location.pathname.replace(/\/$/, "") !== "/goods-detail/" + goodsId) return {error:"unsupported"};
  const clean = (value) => value?.trim().replace(/\s+/g, " ") ?? "";
  const shown = (node) => node && node.getClientRects().length && getComputedStyle(node).visibility !== "hidden";
  const first = (selectors) => Array.from(document.querySelectorAll(selectors)).find(shown);
  const scope = first('main, [class*="goods-detail" i], [class*="product-detail" i], [class*="detail-container" i]');
  const blocked = /访问受限|安全验证|扫码登录后查看|请先登录|商品已下架|商品不存在|暂不支持网页查看/;
  const title = clean(first('h1, [class*="goods-name" i], [class*="product-title" i], [class*="goods-title" i]')?.innerText);
  const meta = (key) => clean(document.querySelector('meta[property="' + key + '"]')?.content);
  const ogTitle = meta("og:title");
  const name = title || (ogTitle && !/^(小红书|xiaohongshu|商品详情)$/i.test(ogTitle) ? ogTitle : "");
  if (blocked.test(name) || (!name && blocked.test(document.body?.innerText?.slice(0, 450) || ""))) return {error:"restricted"};
  const links = new Map();
  const add = (raw, kind) => {
    if (!raw) return;
    try {
      const image = new URL(raw, location.href);
      if (image.protocol === "https:" && !image.username && !image.password &&
          /(?:^|\.)(?:xhscdn\.com|xhsimg\.com)$/i.test(image.hostname) &&
          !image.port && !Array.from(image.searchParams.keys()).some((key) =>
            /token|auth|secret|signature|credential|session|api[-_]?key|ticket|^(?:sign|sig|expires|policy|key)$|^x-(?:amz|oss|goog)-/i.test(key))) {
        const url = image.origin + image.pathname;
        if (!links.has(url)) links.set(url, {url, kind});
      }
    } catch {}
  };
  for (const image of document.querySelectorAll('.carousel-container img.carousel-image, [class*="goods-gallery" i] img')) {
    if (shown(image)) add(image.currentSrc || image.src, "main");
    if (links.size >= 8) break;
  }
  if (links.size === 0) add(meta("og:image"), "main");
  for (const image of document.querySelectorAll('.graphic-detail-container .content-container img, [class*="goods-description" i] img')) {
    if (shown(image) && image.naturalHeight >= 240 && image.naturalWidth >= 240) {
      add(image.currentSrc || image.src, "detail");
    }
    if (links.size >= 12) break;
  }
  if (!name || (!scope && links.size === 0)) return {error:"missing"};
  return {item: {source_url:sourceUrl, note_id:goodsId, content_type:"product", title:name,
    body:meta("og:description"), hashtags:[], images:Array.from(links.values())}};
}
"""


def extract_page(page, platform, timeout=9):
    from playwright.sync_api import Error
    from workspace import SKILL_DIR

    if platform == "taobao":
        file = SKILL_DIR / "tools/taobao-extension/collect.js"
        script = file.read_text(encoding="utf-8").replace("export function", "function", 1)
        evaluator = f"() => {{\n{script}\nreturn inspectProductPage();\n}}"
    else:
        file = SKILL_DIR / "tools/xiaohongshu-extension/extract-note.js"
        script = file.read_text(encoding="utf-8")
        evaluator = f"() => {{\n{script}\nreturn extractCurrentNote(location.pathname, {{includePagePreviews: true}});\n}}"
    stop = monotonic() + timeout
    last_result = {}
    goods = None
    while monotonic() < stop:
        current_url = page.url
        if current_url == "about:blank":
            page.wait_for_timeout(300)
            continue
        try:
            validate_navigation(current_url, platform)
        except ValueError:
            return {"error": "unsupported"}
        parsed = urlsplit(current_url)
        path = parsed.path
        if (parsed.hostname or "").startswith("login.") or RESTRICTED_ROUTE.search(path):
            return {"error": "restricted"}
        goods = GOODS_ROUTE.fullmatch(path) if platform == "xiaohongshu" else None
        try:
            last_result = page.evaluate(XHS_GOODS_SCRIPT, goods.group(1)) if goods else page.evaluate(evaluator)
        except Error as error:
            if "navigation" not in str(error).lower():
                raise
            page.wait_for_timeout(300)
            continue
        item = last_result.get("item")
        if item and item.get("images"):
            return {**last_result, "page_kind": "product" if goods or platform == "taobao" else "note"}
        if last_result.get("error") == "restricted":
            return last_result
        page.wait_for_timeout(300)
    if last_result.get("item"):
        return {**last_result, "page_kind": "product" if platform == "taobao" or goods else "note"}
    return last_result


def read_link(context, platform, url):
    from playwright.sync_api import Error, TimeoutError

    page = context.new_page()
    try:
        try:
            response = page.goto(url, wait_until="commit", timeout=18000)
        except Error as error:
            if isinstance(error, TimeoutError) or not any(message in str(error) for message in (
                "interrupted by another navigation", "ERR_ABORTED",
            )):
                return {"status": "blocked", "reason": "浏览器未能打开目标页。"}
            response = None
        if response and response.status >= 400:
            return {"status": "blocked", "reason": f"目标页返回 HTTP {response.status}。"}
        result = extract_page(page, platform)
        if "item" in result:
            return {"status": "captured", **result}
        if result.get("error") == "restricted":
            return {"status": "blocked", "reason": "页面要求登录、验证或提示访问受限。"}
        if result.get("error") == "unsupported":
            return {"status": "missing", "reason": "链接离开了原平台，未读取跳转后的内容。"}
        if GOODS_ROUTE.fullmatch(urlsplit(page.url).path):
            return {"status": "missing", "reason": "已打开小红书商品页，网页未展示可提取的商品资料。"}
        return {"status": "missing", "reason": "页面没有提供可识别的商品或笔记内容。"}
    except Error:
        return {"status": "blocked", "reason": "浏览器无法读取目标页。"}
    finally:
        page.close()


def launch(launch_chromium, **kwargs):
    from playwright.sync_api import Error

    for options in ({}, {"channel": "msedge"}, {"channel": "chrome"}):
        try:
            return launch_chromium(**kwargs, **options)
        except Error:
            continue
    raise RuntimeError("未找到可启动的 Chromium。请运行 python -m playwright install chromium，或使用本机 Edge/Chrome。")


def get_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("请先安装 requirements-capture.txt 中的浏览器采集依赖。") from error
    return sync_playwright()


def session_path(platform, override=None):
    return override.expanduser().resolve() if override else SESSIONS / f"{platform}.json"


def platform_session(state, platform):
    def supported(host):
        return any(is_domain(host.lstrip(".").lower(), domain) for domain in DOMAINS[platform])

    def allowed_origin(origin):
        parts = urlsplit(origin)
        return parts.scheme == "https" and parts.netloc == parts.hostname and supported(parts.hostname or "")

    return {
        "cookies": [cookie for cookie in state["cookies"] if supported(cookie["domain"])],
        "origins": [item for item in state["origins"] if allowed_origin(item["origin"])],
    }


def read_session(path, platform):
    try:
        state = platform_session(json.loads(path.read_text(encoding="utf-8-sig")), platform)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"无法读取 {platform} 的登录会话，请重新通过 capture-login --save-session 生成。") from error
    if not (state["cookies"] or state["origins"]):
        raise ValueError(f"该会话文件没有 {platform} 的登录资料。")
    return state


def open_login(args):
    from workspace import write_json

    if args.session_file and not args.save_session:
        raise ValueError("--session-file 需要和 --save-session 一起使用。")
    destination = LOGIN_PAGES[args.platform]
    if args.open:
        platform, destination = parse_share(args.open)
        if platform != args.platform:
            raise ValueError("登录平台和分享链接的平台需要一致。")
    with get_playwright() as playwright:
        from playwright.sync_api import Error

        context = launch(playwright.chromium.launch_persistent_context, user_data_dir=PROFILE,
                         headless=False, accept_downloads=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(destination, wait_until="commit", timeout=20000)
            if args.save_session:
                print("请在打开的浏览器完成登录并保持窗口打开，然后回到此终端按 Enter。", file=sys.stderr, flush=True)
                try:
                    input()
                except EOFError as error:
                    raise RuntimeError("请从交互式终端运行登录导出命令。") from error
                if not context.pages:
                    raise RuntimeError("登录窗口已关闭，请保留窗口并重新导出。")
                path = session_path(args.platform, args.session_file)
                state = platform_session(context.storage_state(), args.platform)
                if not (state["cookies"] or state["origins"]):
                    raise RuntimeError("浏览器还没有该平台的登录资料。")
                write_json(path, state)
                return {"ok": True, "platform": args.platform, "session_file": str(path),
                        "message": "会话文件已保存。使用 capture-link --use-session 采集。"}
            while context.pages:
                try:
                    context.pages[-1].wait_for_timeout(500)
                except Error:
                    continue
        except Error as error:
            raise RuntimeError("浏览器未能打开登录页。") from error
        finally:
            context.close()
    return {"ok": True, "message": "登录窗口已关闭。下次采集可加 --use-saved-login。"}


def capture_links(args):
    from workspace import WORKSPACE, write_json
    from library_ingest import import_manifest

    texts = list(args.share)
    if args.from_file:
        texts.append(args.from_file.read_text(encoding="utf-8-sig"))
    links = parse_shares("\n".join(texts))
    if len(links) > 10:
        raise ValueError("一次最多采集十条指定链接。")
    if args.session_file and len({platform for platform, _ in links}) != 1:
        raise ValueError("指定会话文件时，请在同一次采集中使用同一平台的链接。")
    if args.use_saved_login and not PROFILE.exists():
        raise ValueError("请先运行 capture-login 并登录对应平台。")
    session_states = {}
    session_errors = {}
    if args.use_session or args.session_file:
        for platform in dict.fromkeys(platform for platform, _ in links):
            try:
                session_states[platform] = read_session(session_path(platform, args.session_file), platform)
            except ValueError as error:
                session_errors[platform] = str(error)
    output = []
    with get_playwright() as playwright:
        from playwright.sync_api import Error

        browser = None
        saved_context = None
        sessions = {}
        if args.use_saved_login:
            saved_context = launch(playwright.chromium.launch_persistent_context, user_data_dir=PROFILE,
                                   headless=not args.visible, accept_downloads=False)
        else:
            browser = launch(playwright.chromium.launch, headless=not args.visible)
        try:
            for index, (platform, url) in enumerate(links, 1):
                entry = {"index": index, "platform": platform}
                if platform in session_errors:
                    output.append({**entry, "status": "blocked", "reason": session_errors[platform]})
                    continue
                if platform in session_states and platform not in sessions:
                    try:
                        sessions[platform] = browser.new_context(storage_state=session_states[platform], accept_downloads=False)
                    except Error:
                        output.append({**entry, "status": "blocked", "reason": "浏览器无法加载该平台的登录会话，请重新导出。"})
                        continue
                reused = saved_context or sessions.get(platform)
                context = reused or browser.new_context(accept_downloads=False)
                try:
                    result = read_link(context, platform, url)
                finally:
                    if reused is None:
                        context.close()
                if result["status"] != "captured":
                    output.append({**entry, **result})
                    continue
                item = result["item"]
                identity = sha256(item["source_url"].encode("utf-8")).hexdigest()[:16]
                manifest = WORKSPACE / "data" / "link_captures" / f"{platform}-{identity}.json"
                write_json(manifest, {"schema_version": 1, "source": platform, "items": [item]})
                info = {**entry, "status": "captured", "page_kind": result["page_kind"],
                        "title": item.get("title", ""), "source_url": item["source_url"],
                        "image_links": len(item.get("images", [])), "manifest": str(manifest)}
                if not args.links_only:
                    command = "taobao-import" if platform == "taobao" else "xhs-import"
                    info["import"] = import_manifest(SimpleNamespace(command=command, manifest=manifest, download=True))
                output.append(info)
        finally:
            (saved_context or browser).close()
    return {"ok": any(entry["status"] == "captured" for entry in output), "items": output}
