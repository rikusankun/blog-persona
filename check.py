"""陆山君 · 博文红线自检脚本（Blog Edition · Markdown / Hugo）。

用法：
    python check.py 文章.md
    python check.py 文章.md --type long        # short / post / long / auto(默认)
    python check.py 文章.md --no-frontmatter   # 只检查正文，不要求 YAML front matter
    python check.py 样本目录/                   # 批量检查目录下所有 .txt/.md
    python check.py -                          # 从标准输入读

输出：逐条规则 PASS / WARN / FAIL，末尾给结论；有 FAIL 时退出码为 1。
只检查「规则能判」的基础项（格式、标题、字数、禁用词、隐私格式）；
命令准确性、风险提示、来源真实性、是否编造经历等仍需人工判断。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date
from pathlib import Path

SIGNOFF_RE = re.compile(r"——\s*陆山君\s*$")
CJK_ALNUM_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]"
)
FENCE_RE = re.compile(r"^(\s{0,3})(`{3,}|~{3,})(.*)$")
H1_RE = re.compile(r"^\s{0,3}#\s+\S")
HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9-]*(?:\s[^>]*)?/?>")
IMG_NO_ALT_RE = re.compile(r"!\[\s*\]\([^)]+\)")

LENGTH_RANGES = {
    "short": ("短记", 150, 500),
    "post": ("常规文章", 700, 1800),
    "long": ("长教程/深度文", 1500, 4000),
}

# 一出现就判 FAIL 的禁用表达（规则来源：lushanjun_blog.md Layer 0/3、blog_craft.md 红线）
BANNED_PHRASES = [
    "作为一个AI", "作为一个 AI", "作为AI", "作为 AI",
    "希望这篇文章对你有帮助", "希望对你有所帮助", "希望对你有帮助",
    "以上就是全部内容", "综上所述", "总而言之",
    "教你三招", "保姆级", "干货满满", "震惊", "绝绝子", "yyds", "破防",
]

TITLE_CLICKBAIT = ["震惊", "必看", "干货满满", "保姆级", "转疯"]

PRIVACY_PATTERNS = [
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("身份证号", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("邮箱", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("QQ/微信号", re.compile(r"(?:QQ|qq|微信|vx|VX|WeChat)\s*[：:号]?\s*[A-Za-z0-9_-]{5,}")),
]

FRONT_MATTER_KEYS = ["title", "slug", "date", "lastmod", "draft", "description", "categories", "tags"]
ALLOWED_CATEGORIES = {"技术实现", "资源分享", "随笔", "游戏攻略", "模板"}
ALLOWED_TAGS = {
    "Windows", "批处理", "PowerShell", "性能", "Minecraft", "游戏", "AI",
    "知识管理", "资源", "学生优惠", "字体", "模板", "美国", "生活", "钓鱼", "税务",
    "效率", "自托管", "Minecraft", "鬼谷八荒", "SillyTavern", "Ollama", "随笔",
}
POST_PATH_LINK_RE = re.compile(r"\]\((?:https?://[^/)]+)?/p/([^/?#)]+)/?[^)]*\)")
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def _strip_quotes(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        return v[1:-1]
    return v


def parse_list_value(value: str) -> list[str]:
    value = (value or "").strip()
    if value.startswith("[") and "]" in value:
        value = value[1:value.index("]")]
    return [_strip_quotes(item) for item in re.split(r"[,，]", value) if _strip_quotes(item)]


def parse_iso_date(value: str) -> date | None:
    m = DATE_RE.match((value or "").strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def split_front_matter(text: str) -> tuple[dict[str, str] | None, str]:
    """解析开头的 YAML（---）或 TOML（+++）front matter，返回 (dict 或 None, 正文)。"""
    t = text.replace("\r\n", "\n")
    lines = t.split("\n")
    if not lines:
        return None, t
    fence = lines[0].strip()
    if fence not in ("---", "+++"):
        return None, t
    for i in range(1, len(lines)):
        if lines[i].strip() == fence:
            meta: dict[str, str] = {}
            for ln in lines[1:i]:
                m = re.match(r"^\s*([A-Za-z_][\w-]*)\s*[:=]\s*(.*)$", ln)
                if m:
                    meta[m.group(1).strip()] = _strip_quotes(m.group(2))
            return meta, "\n".join(lines[i + 1:]).strip()
    return None, t


def parse(text: str) -> tuple[str, str, dict[str, str] | None]:
    """返回 (标题, 正文, front matter 或 None)。

    标题优先取 front matter 的 title，其次首个 `# ` 一级标题，最后首行非空行。
    """
    meta, rest = split_front_matter(text)
    lines = [ln.rstrip() for ln in rest.split("\n")]
    title = meta.get("title", "").strip() if meta else ""
    body = rest
    if not title:
        for i, ln in enumerate(lines):
            if not ln.strip():
                continue
            s = ln.strip()
            if re.match(r"^#{1,6}\s+", s):
                title = re.sub(r"^#{1,6}\s+", "", s)
                body = "\n".join(lines[i + 1:]).strip()
            else:
                title = s
                body = "\n".join(lines[i + 1:]).strip()
            break
    if meta and not body:
        body = "\n".join(lines).strip()
    return title, body.strip(), meta


def strip_fenced_code(text: str) -> str:
    """去掉围栏代码块，用于禁用词/感叹号/emoji/隐私检查（代码里的符号不算文风）。"""
    out, in_fence, fence_char, fence_len = [], False, "", 0
    for ln in text.split("\n"):
        s = ln.lstrip()
        if not in_fence:
            m = FENCE_RE.match(ln)
            if m:
                in_fence = True
                fence_char = m.group(2)[0]
                fence_len = len(m.group(2))
                continue
            out.append(ln)
        else:
            if s.startswith(fence_char * fence_len) and s.strip(fence_char).strip() == "":
                in_fence = False
    return "\n".join(out)


def check_markdown(body: str) -> list[tuple[str, str, str]]:
    """Markdown 格式卫生检查（容错地忽略围栏代码块内部）。"""
    res: list[tuple[str, str, str]] = []
    prose = strip_fenced_code(body)

    # 一级标题（标题应放 front matter）
    h1s = [ln.strip() for ln in prose.split("\n") if H1_RE.match(ln)]
    if h1s:
        res.append(("FAIL", "一级标题", f"正文不要用 `#` 一级标题（标题写进 front matter）：{h1s[0][:20]}"))
    else:
        res.append(("PASS", "一级标题", "正文无 `#` 一级标题"))

    # 围栏代码块：是否闭合、是否标语言
    fences = []
    for ln in body.split("\n"):
        m = FENCE_RE.match(ln)
        if m:
            fences.append(m)
    if len(fences) % 2 == 1:
        res.append(("FAIL", "代码块", "围栏代码块未闭合（``` 数量为奇数）"))
    else:
        no_lang = [m.group(3).strip() for m in fences[0::2] if not m.group(3).strip()]
        if no_lang:
            res.append(("WARN", "代码块语言", f"有 {len(no_lang)} 个代码块未标注语言"))
        elif fences:
            res.append(("PASS", "代码块语言", f"{len(fences) // 2} 个代码块均已标注语言"))
        else:
            res.append(("PASS", "代码块", "无围栏代码块"))

    # 图片 alt
    if IMG_NO_ALT_RE.search(body):
        res.append(("FAIL", "图片 alt", "Markdown 图片缺少 alt 文本"))
    else:
        res.append(("PASS", "图片 alt", "无缺 alt 的图片"))

    # 内联 HTML（排除代码块）
    html = HTML_TAG_RE.findall(prose)
    if html:
        res.append(("FAIL", "内联 HTML", f"出现 {len(html)} 处：" + " ".join(html[:3])))
    else:
        res.append(("PASS", "Markdown 格式", "无内联 HTML，正文为 Markdown"))

    return res


def visible_len(text: str) -> int:
    """去空白、去落款、去 fence 行后的字数（按字符计）。"""
    t = SIGNOFF_RE.sub("", text.strip())
    t = "\n".join(ln for ln in t.split("\n") if not FENCE_RE.match(ln))
    return len(re.sub(r"\s", "", t))


class Report:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, str]] = []

    def add(self, level: str, rule: str, detail: str) -> None:
        self.items.append((level, rule, detail))

    @property
    def failed(self) -> bool:
        return any(lv == "FAIL" for lv, _, _ in self.items)

    def render(self) -> str:
        mark = {"PASS": "[PASS]", "WARN": "[WARN]", "FAIL": "[FAIL]", "INFO": "[INFO]"}
        out = []
        for lv, rule, detail in self.items:
            out.append(f"{mark.get(lv, lv)} {rule}" + (f"：{detail}" if detail else ""))
        return "\n".join(out)


def check(
    text: str,
    kind: str = "auto",
    require_frontmatter: bool = True,
    known_slugs: set[str] | None = None,
) -> Report:
    rep = Report()
    title, body, meta = parse(text)
    body_wo_sign = SIGNOFF_RE.sub("", body.strip()).strip()
    prose = strip_fenced_code(body_wo_sign)
    n = visible_len(body_wo_sign)

    # ---- front matter ----
    if meta is not None:
        missing = [k for k in FRONT_MATTER_KEYS if not meta.get(k, "").strip()]
        if missing:
            rep.add("WARN", "front matter", "缺少字段：" + "、".join(missing))
        else:
            rep.add("PASS", "front matter", "字段齐全（title/slug/date/lastmod/draft/description/categories/tags）")
        slug = meta.get("slug", "").strip()
        if slug and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            rep.add("WARN", "slug", f"建议英文小写加连字符：{slug}")
        elif slug:
            rep.add("PASS", "slug", slug)
        draft = meta.get("draft", "").strip().lower()
        if draft and draft not in ("true", "false"):
            rep.add("WARN", "draft", f"应为 true/false：{draft}")
        date_s = meta.get("date", "").strip()
        if date_s and not DATE_RE.match(date_s):
            rep.add("WARN", "date", f"建议 ISO 格式 YYYY-MM-DD：{date_s}")

        lastmod_s = meta.get("lastmod", "").strip()
        d_date = parse_iso_date(date_s)
        d_lastmod = parse_iso_date(lastmod_s)
        if lastmod_s and not DATE_RE.match(lastmod_s):
            rep.add("WARN", "lastmod", f"建议 ISO 格式 YYYY-MM-DD：{lastmod_s}")
        if d_date and d_lastmod and d_lastmod < d_date:
            rep.add("WARN", "日期顺序", f"lastmod（{lastmod_s[:10]}）早于 date（{date_s[:10]}）")

        description = meta.get("description", "").strip()
        if description:
            desc_len = visible_len(description)
            if 20 <= desc_len <= 60:
                rep.add("PASS", "description 长度", f"{desc_len} 字")
            else:
                rep.add("WARN", "description 长度", f"{desc_len} 字，建议 20–60 字")

        categories = parse_list_value(meta.get("categories", ""))
        if not categories:
            rep.add("WARN", "categories", "缺少分类")
        elif len(categories) != 1:
            rep.add("WARN", "categories", f"建议恰好 1 个主分类，当前 {len(categories)} 个")
        else:
            category = categories[0]
            if category in ALLOWED_CATEGORIES:
                rep.add("PASS", "categories", category)
            else:
                rep.add("WARN", "categories", f"非常用分类：{category}；允许：{'、'.join(sorted(ALLOWED_CATEGORIES))}")

        tags = parse_list_value(meta.get("tags", ""))
        if not (2 <= len(tags) <= 5):
            rep.add("WARN", "tags 数量", f"建议 2–5 个标签，当前 {len(tags)} 个")
        unknown_tags = [tag for tag in tags if tag not in ALLOWED_TAGS]
        if unknown_tags:
            rep.add("WARN", "tags 词表", "未复用常用标签：" + "、".join(unknown_tags))
        elif tags:
            rep.add("PASS", "tags", "、".join(tags))
    elif require_frontmatter:
        rep.add("WARN", "front matter", "未找到 YAML front matter（Hugo 文章需 title/slug/date/draft 等）")
    else:
        rep.add("INFO", "front matter", "已跳过")

    # ---- 结构 ----
    if title:
        rep.add("PASS", "有标题", title)
    else:
        rep.add("FAIL", "有标题", "未找到标题（front matter 的 title 或首行）")
    if n > 0:
        rep.add("PASS", "有正文", f"{n} 字")
    else:
        rep.add("FAIL", "有正文", "正文为空")
    if SIGNOFF_RE.search(body.strip()):
        rep.add("PASS", "落款", "—— 陆山君")
    else:
        rep.add("INFO", "落款", "未写落款（可选）")

    # ---- 标题规范 ----
    if title:
        tlen = len(CJK_ALNUM_RE.findall(title))
        if 4 <= tlen <= 30:
            rep.add("PASS", "标题字数(4–30)", f"{tlen} 字")
        else:
            rep.add("WARN", "标题字数(4–30)", f"{tlen} 字，建议 4–30 字")
        if re.search(r"[!！]", title):
            rep.add("WARN", "标题感叹号", "技术文章标题建议少用感叹号；用户明确要求旧站风格时可保留")
        else:
            rep.add("PASS", "标题标点", "无感叹号")
        hit = [w for w in TITLE_CLICKBAIT if w in title]
        if hit:
            rep.add("FAIL", "标题党", "命中：" + "、".join(hit))
        else:
            rep.add("PASS", "标题党", "未命中标题党词")
        if EMOJI_RE.search(title):
            rep.add("FAIL", "标题 emoji", "标题含 emoji")
        else:
            rep.add("PASS", "标题 emoji", "无")

    # ---- 字数 ----
    if kind in LENGTH_RANGES:
        name, lo, hi = LENGTH_RANGES[kind]
        if lo <= n <= hi:
            rep.add("PASS", f"字数({name} {lo}–{hi})", f"{n} 字")
        elif lo * 0.85 <= n <= hi * 1.15:
            rep.add("WARN", f"字数({name} {lo}–{hi})", f"{n} 字，贴近边界")
        else:
            rep.add("FAIL", f"字数({name} {lo}–{hi})", f"{n} 字，超出范围")
    else:
        if 150 <= n <= 4000:
            rep.add("PASS", "字数(150–4000)", f"{n} 字（短记 150–500 / 常规 700–1800 / 长教程 1500–4000）")
        elif n < 150:
            rep.add("WARN", "字数(150–4000)", f"{n} 字，内容可能过短")
        else:
            rep.add("WARN", "字数(150–4000)", f"{n} 字，长教程可接受；若信息重复建议拆分")

    # ---- Markdown 格式 ----
    for item in check_markdown(body):
        rep.add(*item)

    # ---- 站内文章链接 ----
    internal_slugs = POST_PATH_LINK_RE.findall(body)
    if internal_slugs:
        if known_slugs:
            missing = sorted({slug for slug in internal_slugs if slug not in known_slugs})
            if missing:
                rep.add("WARN", "站内链接", "以下 /p/ slug 未在文章索引中找到：" + "、".join(missing))
            else:
                rep.add("PASS", "站内链接", f"{len(internal_slugs)} 个 /p/ 链接均可对应已有 slug")
        else:
            rep.add("INFO", "站内链接", f"发现 {len(internal_slugs)} 个 /p/ 链接；未提供文章索引，跳过存在性校验")

    # ---- 感叹号（按正文 prose，代码内符号不算） ----
    excl = prose.count("!") + prose.count("！")
    if excl >= 5:
        rep.add("WARN", "感叹号密度", f"出现 {excl} 个，技术文章建议减少情绪性感叹号")
    else:
        rep.add("PASS", "感叹号密度", f"{excl} 个")

    # ---- emoji ----
    em = EMOJI_RE.findall(prose + title)
    if em:
        rep.add("INFO", "emoji", f"出现 {len(em)} 个；默认克制，旧站风格或用户明确要求时可保留")
    else:
        rep.add("PASS", "emoji", "无")

    # ---- 禁用表达 / 流行语 ----
    banned = [w for w in BANNED_PHRASES if w in prose]
    if banned:
        rep.add("FAIL", "禁用表达", "命中：" + "、".join(dict.fromkeys(banned)))
    else:
        rep.add("PASS", "禁用表达", "未命中")

    # ---- 隐私格式（只检查正文，front matter 邮箱等不算） ----
    priv = []
    for name, pat in PRIVACY_PATTERNS:
        if pat.search(prose):
            priv.append(name)
    if priv:
        rep.add("FAIL", "隐私信息", "疑似出现：" + "、".join(priv))
    else:
        rep.add("PASS", "隐私信息", "未发现电话/邮箱/证件号等格式")

    # ---- 人工项 ----
    rep.add("INFO", "需人工判断", "命令与配置是否准确 / 风险和回滚是否说明 / 是否编造经历或数据 / 法规和链接是否仍有效")
    return rep


def iter_inputs(args_files: list[str]) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for f in args_files:
        if f == "-":
            items.append(("<stdin>", sys.stdin.read()))
            continue
        p = Path(f)
        if p.is_dir():
            for q in sorted(p.rglob("*")):
                if q.suffix.lower() in {".txt", ".md"} and q.is_file():
                    items.append((str(q), q.read_text(encoding="utf-8")))
        elif p.is_file():
            items.append((str(p), p.read_text(encoding="utf-8")))
        else:
            items.append((f, ""))
            print(f"[警告] 找不到文件：{f}", file=sys.stderr)
    return items


def load_content_slugs(content_dir: str | None) -> set[str]:
    candidates = []
    if content_dir:
        candidates.append(Path(content_dir))
    env_dir = os.environ.get("BLOG_CONTENT_DIR") or os.environ.get("HUGO_CONTENT_DIR")
    if env_dir:
        candidates.append(Path(env_dir))

    slugs: set[str] = set()
    for directory in candidates:
        if not directory.is_dir():
            continue
        for path in directory.glob("*.md"):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            meta, _ = split_front_matter(text)
            slug = ((meta or {}).get("slug") or path.stem).strip()
            if slug:
                slugs.add(slug)
    return slugs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="陆山君博文红线自检（Markdown / Hugo）")
    ap.add_argument("files", nargs="+", help="文章文件、目录，或 - 表示标准输入")
    ap.add_argument("--type", dest="kind", default="auto",
                    choices=["auto", "short", "post", "long"],
                    help="文章档位：short 碎记 / post 常规随笔 / long 长文 / auto（默认）")
    ap.add_argument("--no-frontmatter", action="store_true",
                    help="不检查 YAML front matter（只看正文）")
    ap.add_argument("--content-dir", default=None,
                    help="Hugo content/post 目录，用于校验 /p/<slug>/ 内链；也可用 BLOG_CONTENT_DIR")
    ns = ap.parse_args(argv)

    items = [(name, text) for name, text in iter_inputs(ns.files) if text.strip()]
    known_slugs = load_content_slugs(ns.content_dir)

    input_slugs: dict[str, list[str]] = {}
    for name, text in items:
        meta, _ = split_front_matter(text)
        slug = ((meta or {}).get("slug") or "").strip()
        if slug:
            known_slugs.add(slug)
            input_slugs.setdefault(slug, []).append(name)

    any_fail = False
    for name, text in items:
        rep = check(
            text,
            ns.kind,
            require_frontmatter=not ns.no_frontmatter,
            known_slugs=known_slugs or None,
        )
        status = "不通过" if rep.failed else "通过（红线索性）"
        print(f"\n=== {name} ===\n{rep.render()}\n结论：{status}")
        any_fail = any_fail or rep.failed

    duplicates = {slug: names for slug, names in input_slugs.items() if len(names) > 1}
    if duplicates:
        any_fail = True
        print("\n=== slug 重复 ===")
        for slug, names in duplicates.items():
            print(f"[FAIL] {slug}: " + "、".join(names))

    if ns.content_dir and not known_slugs:
        print(f"\n[警告] 文章目录没有读取到 Markdown：{ns.content_dir}", file=sys.stderr)

    return 1 if any_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())