def render(original: bytes, data: dict) -> bytes:
    text = original.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    courses = data["courses"]
    groups = {}
    for c in sorted(courses, key=lambda c: (c["category"], c["name"])):
        link = f"[{c['name']}](https://garlicba.github.io/NJUPT-Final/courses/{c['slug']}/)"
        groups.setdefault(c["category"], []).append(link)
    blocks = {
        "STATS": [f"已收录 {len(courses)} 门课程、{len(data['materials'])} 份资料。"],
        "COURSES": [f"- {category}：{' · '.join(links)}" for category, links in groups.items()],
        "UPDATES": [f"- [{u['date']}] {u['summary']}" for u in data["updates"][:10]],
    }
    for block, lines in blocks.items():
        start, end = [f"<!-- AUTO:{block}:{side} -->" for side in ("START", "END")]
        if text.count(start) != 1 or text.count(end) != 1:
            raise ValueError(f"README 的 {block} 标记缺失或重复")
        left, right = text.index(start) + len(start), text.index(end)
        if right < left or "<!-- AUTO:" in text[left:right]:
            raise ValueError(f"README 的 {block} 标记顺序错误")
        text = text[:left] + newline + newline.join(lines) + newline + text[right:]
    return text.encode()
