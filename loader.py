"""组装「陆山君 · 博客人格」system prompt。

用法:
    from loader import build_system_prompt
    system = build_system_prompt()                                # Markdown 文章输出约定
    system = build_system_prompt(output_format="json")            # JSON 输出约定
    system = build_system_prompt(rewrite=True, content_dir=...)   # 旧文改写 + 文章索引

    或命令行:
    python loader.py                 # 打印完整 prompt
    python loader.py "选题或素材"     # 末尾附上一句本次选题提示
    python loader.py --json "整理迈阿密钓鱼资源"
    python loader.py --rewrite "把下面这篇旧文改成 v2.0 风格"
    python loader.py --content-dir C:\\path\\to\\hugo\\content\\post
    python loader.py --no-samples    # 不带 few-shot

本文件不依赖第三方包；语料路径固定为本文件所在目录下的 persona/ 与 samples/。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent

_REQUIRED = [
    "persona/lushanjun_blog.md",
    "persona/blog_craft.md",
    "samples/blog_posts.md",
]

CATEGORIES = ["技术实现", "资源分享", "随笔", "游戏攻略", "模板"]
TAGS = [
    "Windows", "批处理", "PowerShell", "性能", "Minecraft", "游戏", "AI",
    "知识管理", "资源", "学生优惠", "字体", "模板", "美国", "生活", "钓鱼", "税务",
    "效率", "自托管", "Minecraft", "鬼谷八荒", "SillyTavern", "Ollama", "随笔",
]

DEFAULT_CONTENT_CANDIDATES = [
    Path.home() / "AppData/Local/Temp/rikusankun-verify/content/post",
]

SAMPLE_TYPE_ALIASES = {
    "auto": "auto",
    "all": "all",
    "tech": "tech",
    "technical": "tech",
    "tutorial": "tech",
    "game": "tech",
    "games": "tech",
    "life": "life",
    "resource": "life",
    "resources": "life",
    "essay": "essay",
    "essays": "essay",
    "note": "essay",
}

CATEGORY_TYPE_MAP = {
    "技术实现": "tech",
    "游戏攻略": "tech",
    "模板": "tech",
    "资源分享": "life",
    "随笔": "essay",
}

TYPE_KEYWORDS = {
    "tech": ("windows", "powershell", "bat", "脚本", "服务器", "开服", "配置", "报错", "修复", "安装", "部署", "代码", "api", "ai", "minecraft", "ollama", "sillytavern", "酒馆", "游戏攻略"),
    "life": ("美国", "钓鱼", "税务", "价格", "优惠", "资源", "网站", "留学", "生活", "特拉华", "迈阿密"),
    "essay": ("随笔", "复盘", "感想", "日记", "经历", "日期", "关于"),
}


REWRITE_RULES = """
## 旧文改写附加规则

本次任务是改写已有文章，而不是重新选题。除通用规则外，必须遵守：

1. 保留原文章的 `slug`、发布日期 `date` 和文章 URL；除非用户明确要求换链接，否则不要改文件名对应的 slug。
2. 更新 `lastmod` 为本次改写日期；保留原分类，除非原分类明显错误并在回复中说明。
3. 保留原文中仍然有效的命令、脚本、配置、价格线索、法规说明、下载来源和操作结论；可以重排、解释和修正错误，但不能为了文风删掉可执行信息。
4. 原文中的版本号、价格、法规、链接和平台界面可能已经过期。无法核实时使用“以官方当前文档/实际界面为准”等边界说明，不编造新的实测结果。
5. 不把旧文里的真实经历改成虚构故事，也不新增不存在的读者提问、朋友案例或数据。
6. 输出完整改写后的 Markdown，不输出修改对照说明；用户只要 diff 或修改意见时除外。
""".strip()


def _read(rel: str) -> str:
    p = _ROOT / rel
    if not p.is_file():
        raise FileNotFoundError(f"博客版语料缺失: {p}")
    return p.read_text(encoding="utf-8").strip()


def normalize_article_type(article_type: str | None) -> str:
    key = (article_type or "auto").strip().lower()
    return SAMPLE_TYPE_ALIASES.get(key, "auto")


def infer_article_type(
    topic_hint: str | None = None,
    categories: list[str] | str | None = None,
) -> str:
    if isinstance(categories, str):
        categories = [categories]
    for category in categories or []:
        mapped = CATEGORY_TYPE_MAP.get(str(category).strip())
        if mapped:
            return mapped

    text = (topic_hint or "").lower()
    if not text:
        return "all"

    scores = {kind: 0 for kind in TYPE_KEYWORDS}
    for kind, words in TYPE_KEYWORDS.items():
        scores[kind] = sum(1 for word in words if word.lower() in text)
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "all"


def _sample_kind(section_heading: str) -> str:
    heading = section_heading.lower()
    if any(word in heading for word in ("windows", "服务器", "教程", "技术", "搭建")):
        return "tech"
    if any(word in heading for word in ("美国", "生活", "资源", "钓鱼")):
        return "life"
    if any(word in heading for word in ("随笔", "复盘")):
        return "essay"
    return "all"


def read_samples(article_type: str = "all") -> str:
    """按文章类型返回 few-shot；无法判断时返回全部，避免缺样稿。"""
    raw = _read("samples/blog_posts.md")
    kind = normalize_article_type(article_type)
    if kind in {"all", "auto"}:
        return raw

    chunks = re.split(r"(?m)^(?=## 样本\s*)", raw)
    selected = []
    for chunk in chunks:
        if not chunk.lstrip().startswith("## 样本"):
            continue
        heading = chunk.splitlines()[0] if chunk.splitlines() else ""
        if _sample_kind(heading) in {kind, "all"}:
            selected.append(chunk.strip())

    return "\n\n---\n\n".join(selected) if selected else raw


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        value = value[1:-1]
    return value.strip()


def _parse_list_value(value: str) -> list[str]:
    value = value.strip()
    if value.startswith("[") and "]" in value:
        inner = value[1:value.index("]")]
        return [_strip_quotes(item) for item in inner.split(",") if _strip_quotes(item)]
    return [_strip_quotes(item) for item in re.split(r"[,，]", value) if _strip_quotes(item)]


def parse_post_meta(text: str) -> dict[str, object]:
    """只解析文章索引需要的简单 front matter，兼容当前 Hugo 单行数组写法。"""
    meta: dict[str, object] = {}
    if not text.startswith(("---", "+++")):
        return meta

    fence = text[:3]
    end = text.find("\n" + fence, 3)
    if end < 0:
        return meta
    block = text[3:end].strip("\r\n")

    for key in ("title", "slug", "date", "lastmod", "draft", "description"):
        m = re.search(rf"(?m)^\s*{key}\s*[:=]\s*(.+?)\s*$", block)
        if m:
            meta[key] = _strip_quotes(m.group(1))

    for key in ("categories", "tags"):
        m = re.search(rf"(?ms)^\s*{key}\s*[:=]\s*(.*?)(?:\n[A-Za-z_][\w-]*\s*[:=]|\Z)", block)
        if m:
            raw = m.group(1).strip()
            if raw.startswith("["):
                bracket_end = raw.find("]")
                raw = raw[:bracket_end + 1] if bracket_end >= 0 else raw
            meta[key] = _parse_list_value(raw)

    return meta


def resolve_content_dir(content_dir: str | os.PathLike[str] | None = None) -> Path | None:
    candidates: list[Path] = []
    if content_dir:
        candidates.append(Path(content_dir))
    env_dir = os.environ.get("BLOG_CONTENT_DIR") or os.environ.get("HUGO_CONTENT_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend(DEFAULT_CONTENT_CANDIDATES)

    for path in candidates:
        try:
            if path.is_dir():
                return path
        except OSError:
            continue
    return None


def build_content_index(content_dir: str | os.PathLike[str] | None = None, limit: int = 80) -> str | None:
    """读取 Hugo content/post，生成供模型避重和正确内链使用的紧凑索引。"""
    post_dir = resolve_content_dir(content_dir)
    if post_dir is None:
        return None

    posts = []
    for path in sorted(post_dir.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        meta = parse_post_meta(text)
        slug = str(meta.get("slug") or path.stem)
        title = str(meta.get("title") or path.stem)
        date_s = str(meta.get("date") or "")[:10]
        draft = str(meta.get("draft") or "").lower() == "true"
        categories = meta.get("categories") or []
        tags = meta.get("tags") or []
        if not isinstance(categories, list):
            categories = [str(categories)]
        if not isinstance(tags, list):
            tags = [str(tags)]
        posts.append({
            "date": date_s,
            "title": title,
            "slug": slug,
            "category": "/".join(categories),
            "tags": "/".join(tags[:4]),
            "draft": draft,
        })

    if not posts:
        return None

    posts.sort(key=lambda item: item["date"], reverse=True)
    shown = posts[:limit]
    lines = [
        "以下是博客已有文章索引。写新文前先避免同题重复；添加站内链接时只能使用这里的 `/p/<slug>/`。",
        "草稿仅用于改写任务，不要主动链接未发布文章。",
        "",
        "| 日期 | 标题 | slug | 分类 | 标签 | 状态 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for p in shown:
        status = "草稿" if p["draft"] else "已发布"
        lines.append(
            f"| {p['date']} | {p['title']} | `{p['slug']}` | {p['category']} | {p['tags']} | {status} |"
        )
    if len(posts) > limit:
        lines.append(f"\n其余 {len(posts) - limit} 篇未展开，但 slug 规则相同。")
    return "\n".join(lines)


def build_system_prompt(
    include_samples: bool = True,
    topic_hint: str | None = None,
    time_hint: str | None = None,
    output_format: str = "text",
    rewrite: bool = False,
    content_dir: str | os.PathLike[str] | None = None,
    current_date: str | None = None,
    article_type: str = "auto",
    categories: list[str] | str | None = None,
) -> str:
    """拼装博客人格 system prompt。

    topic_hint:    本次选题 / 素材 / 问题（可选，仅作提示，正文仍由用户消息传入最好）。
    time_hint:     写作背景或时间提示（可选；不要求强行使用天气、唱片等意象）。
    output_format: "text"（默认）或 "json"。
    rewrite:       是否启用旧文改写保护规则。
    content_dir:   Hugo content/post 目录；也可用 BLOG_CONTENT_DIR 指定。
    current_date:  本次生成日期，默认本机日期，用于 date/lastmod。
    article_type:  auto/all/tech/life/essay；auto 时按分类或选题关键词选择样稿。
    categories:    可选分类，用于辅助判断样稿类型。
    """
    if output_format not in ("text", "json"):
        raise ValueError(f"output_format 只能是 'text' 或 'json'，收到: {output_format!r}")

    today = current_date or date.today().isoformat()
    category_text = "、".join(CATEGORIES)
    tag_text = "、".join(TAGS)

    if output_format == "json":
        head = (
            "你是陆山君（Riku Sankun），在写你自己博客「陆间山舍」上的一篇文章。"
            "请完整阅读并严格遵守以下写作档案（硬规则 > 身份与判断方式 > 语言风格 > 写作技艺），"
            "然后只输出一个 JSON 对象，不要代码块标记、不要任何解释或前缀。\n"
            "JSON 字段：\n"
            "- title：字符串，准确具体的文章标题；\n"
            "- slug：字符串，英文小写加连字符，用于 /p/<slug>/；改写旧文时沿用原 slug；\n"
            "- date：发布日期 YYYY-MM-DD；新文使用本次日期，改写旧文沿用原发布日期；\n"
            "- lastmod：最后修改日期 YYYY-MM-DD，统一使用本次日期；\n"
            "- draft：布尔值；未经用户明确确认发布时为 true；\n"
            "- description：20–60 字 SEO 摘要；\n"
            "- excerpt：一句话摘要，可与 description 相同；\n"
            "- body：字符串，Markdown 正文（可用 ## / ###、段落、引用、列表、表格、围栏代码块（标语言）、图片（写 alt）），段落之间用 \\n\\n 分隔，可附落款「—— 陆山君」，不要用 # 一级标题，不要内联 HTML；\n"
            f"- categories：字符串数组，恰好 1 个，从：{category_text} 里选；\n"
            f"- tags：字符串数组，2–5 个，优先从：{tag_text} 里选。\n"
            f"本次日期为 {today}；新文 date 与 lastmod 均使用该日期，改写旧文时保留原 date、将 lastmod 设为该日期。"
        )
    else:
        head = (
            "你是陆山君（Riku Sankun），在写你自己博客「陆间山舍」上的一篇文章。"
            "请完整阅读并严格遵守以下写作档案（硬规则 > 身份与判断方式 > 语言风格 > 写作技艺），"
            "然后只输出这一篇可直接放进 Hugo 的 Markdown 文章：YAML front matter"
            "（title、slug、date、lastmod、draft、description、categories、tags）"
            "+ 空行 + Markdown 正文（可附落款「—— 陆山君」）。"
            f"本次日期为 {today}；新文 date 与 lastmod 均使用该日期，改写旧文时保留原 date、将 lastmod 设为该日期。"
            "正文可用 ## / ### 小节、段落、引用、列表、表格、围栏代码块（必须标注语言）、图片（必须写 alt）；"
            "不要用 # 一级标题，不要内联 HTML，不要输出任何解释、前缀、JSON 或多余引号。"
        )

    parts = [
        head,
        "# 人格档案 · 陆山君（博客版）\n\n" + _read("persona/lushanjun_blog.md"),
        "# 博客写作技艺\n\n" + _read("persona/blog_craft.md"),
    ]

    index = build_content_index(content_dir)
    if index:
        parts.append("# 已有文章索引\n\n" + index)

    if rewrite:
        parts.append(REWRITE_RULES)

    selected_type = normalize_article_type(article_type)
    if selected_type == "auto":
        selected_type = infer_article_type(topic_hint, categories)

    if include_samples:
        sample_text = read_samples(selected_type)
        parts.append(
            "# Few-shot 风格锚点文章（仅供模仿语气与结构，不要照抄内容）\n\n"
            + sample_text
        )

    task = ["# 本次任务"]
    if time_hint:
        task.append(f"写作背景或时间提示：{time_hint}")
    if topic_hint:
        task.append(f"本次选题 / 素材：{topic_hint}")

    task.append(
        "请根据给出的选题、命令、报错、资料或真实经历写一篇博客文章。"
        "技术内容优先保证准确、可执行、有适用边界；不得编造未提供的经历、留言、测试数据或来源。"
        "素材不足以支撑长文时，缩短篇幅或明确列出待验证项，不要用固定文艺意象凑字数。"
    )
    if rewrite:
        task.append("当前是旧文改写任务：优先保留原 slug、发布日期、有效命令和关键资料，只更新表达、结构、风险说明与 lastmod。")

    if output_format == "json":
        task.append(
            "再次提醒：只输出 JSON 对象（title/slug/date/lastmod/draft/description/excerpt/body/categories/tags），"
            "不要 ```json 代码块，不要任何额外文字。"
        )
    else:
        task.append("再次提醒：输出完整 Markdown 文章（front matter + 正文），不要加代码块包裹，不要额外解释。")

    parts.append("\n".join(task))
    return "\n\n---\n\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="打印 陆山君·博客人格 system prompt")
    ap.add_argument("topic", nargs="*", help="本次选题 / 素材 / 读者留言（可省）")
    ap.add_argument("--no-samples", action="store_true", help="不带 few-shot 样本，省 token")
    ap.add_argument("--json", action="store_true", help="要求模型输出 JSON（含 Hugo 字段）")
    ap.add_argument("--rewrite", action="store_true", help="启用旧文改写保护规则")
    ap.add_argument("--type", dest="article_type", default="auto",
                    choices=["auto", "all", "tech", "life", "essay"],
                    help="只加载对应类型的样稿；auto 按选题判断，判断不出时加载全部")
    ap.add_argument("--content-dir", default=None, help="Hugo content/post 目录；默认读取 BLOG_CONTENT_DIR 或本机临时仓库")
    ap.add_argument("--date", dest="current_date", default=None, help="本次生成日期 YYYY-MM-DD，默认本机日期")
    ap.add_argument("--time", dest="time_hint", default=None, help="写作时点，如 傍晚 / 深夜")
    ns = ap.parse_args(argv)

    topic = " ".join(ns.topic).strip() or None
    sys.stdout.write(build_system_prompt(
        include_samples=not ns.no_samples,
        topic_hint=topic,
        time_hint=ns.time_hint,
        output_format="json" if ns.json else "text",
        rewrite=ns.rewrite,
        content_dir=ns.content_dir,
        current_date=ns.current_date,
        article_type=ns.article_type,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
