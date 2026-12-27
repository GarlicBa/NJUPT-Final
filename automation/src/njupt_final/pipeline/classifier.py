"""Rule-based annotation. Raw names and extracted text never become public metadata."""

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Protocol

from .extractor import INJECTION, Evidence

BASIC, CS, EE = "公共基础课", "计算机类", "通信与电子类"
# slug, display name, category, pinyin, initials, common aliases
COURSES = [
    (
        "calculus",
        "高等数学",
        BASIC,
        "gaodengshuxue",
        "gdsx",
        "高数 高数上 高数下 高数一 高数二 高数1 高数2 高等数学一 高等数学二 高数A上 高数A下 高等数学A上 高等数学A下",
    ),
    ("linear-algebra", "线性代数", BASIC, "xianxingdaishu", "xxds", "线代"),
    (
        "probability",
        "概率论与数理统计",
        BASIC,
        "gailvlunyushulitongji",
        "gllysltj",
        "概统 概率论 概率统计",
    ),
    ("physics", "大学物理", BASIC, "daxuewuli", "dxwl", "大物"),
    ("english", "大学英语", BASIC, "daxueyingyu", "dxyy", "大英"),
    ("c-programming", "C语言程序设计", CS, "cyuyanchengxusheji", "cyycxsj", "C语言 C程序设计"),
    ("data-structures", "数据结构", CS, "shujujiegou", "sjjg", "数构"),
    ("operating-systems", "操作系统", CS, "caozuoxitong", "czxt", "OS"),
    ("computer-networks", "计算机网络", CS, "jisuanjiwangluo", "jsjwl", "计网 计算机网络原理"),
    (
        "computer-organization",
        "计算机组成原理",
        CS,
        "jisuanjizuchengyuanli",
        "jsjzcyl",
        "计组 计算机组成",
    ),
    ("databases", "数据库原理", CS, "shujukuyuanli", "sjkyl", "数据库 数据库系统"),
    ("circuits", "电路分析", EE, "dianlufenxi", "dlfx", "电路 电路分析基础 电路理论"),
    ("analog-electronics", "模拟电子技术", EE, "monidianzijishu", "mndzjs", "模电 模拟电路"),
    ("digital-electronics", "数字电子技术", EE, "shuzidianzijishu", "szdzjs", "数电 数字电路"),
    ("signals-and-systems", "信号与系统", EE, "xinhaoyuxitong", "xhyxt", "信号系统 信系"),
    ("communications", "通信原理", EE, "tongxinyuanli", "txyl", "通原"),
    ("dsp", "数字信号处理", EE, "shuzixinhaochuli", "szxhcl", "DSP"),
]
TYPES = {
    "历年公开试卷": ("试卷", "真题", "公开卷", "期末卷", "期末考试卷"),
    "习题及答案": ("练习", "习题", "答案", "题库", "例题", "作业"),
    "复习重点": ("复习重点", "复习提纲", "重点", "考点", "复习", "提纲"),
    "知识点总结": ("知识点", "总结", "归纳", "公式", "思维导图"),
    "课程笔记": ("笔记", "课堂记录", "notes"),
    "课程课件": ("课件", "讲义", "ppt"),
    "其他资料": ("其他资料",),
}
# Only these literal terms may travel from document evidence into a public summary.
CONCEPTS = [
    "极限",
    "导数",
    "积分",
    "级数",
    "行列式",
    "矩阵",
    "特征值",
    "概率分布",
    "假设检验",
    "线性方程组",
    "电磁场",
    "光学",
    "翻译",
    "阅读理解",
    "指针",
    "链表",
    "二叉树",
    "排序",
    "进程调度",
    "死锁",
    "虚拟内存",
    "路由",
    "子网划分",
    "流水线",
    "缓存",
    "事务",
    "关系代数",
    "逻辑门",
    "放大器",
    "傅里叶变换",
    "采样定理",
    "调制",
]


def describe(course, kind, year, concepts):
    tags = [course["name"], kind, *concepts]
    if year:
        tags.append(str(year))
    focus = "，涉及" + "、".join(concepts) if concepts else ""
    return {"keywords": tags, "summary": f"{course['name']}的{kind}{focus}。"}


YEAR = re.compile(r"(?<!\d)(20\d{2}|2100)(?!\d)")
UNSAFE_TITLE = re.compile(
    r"qq|群号|微信|私密|内部|机密|保密|密码|token|secret|api[-_ ]?key|"
    r"local_path|approval_log|https?|\d{5}|[^\w\s（）()，、·。—+\-【】]",
    re.IGNORECASE,
)


class LLMClassifier(Protocol):
    """Optional extension for explicitly authorized callers. The CLI never invokes it."""

    def classify(self, sanitized_text: str) -> dict: ...


LLM_ENABLED = False


def normalize(value):
    return re.sub(r"[\s_()（）\-./]+", "", unicodedata.normalize("NFKC", value).lower())


def catalog(existing=()):
    courses = {c["slug"]: c for c in existing}
    for slug, name, category, pinyin, initials, aliases in COURSES:
        # Reuse slugs from an existing public catalog when integrating the web snapshot.
        match = next(
            (
                c
                for c in existing
                if normalize(c["name"]) in {normalize(n) for n in [name, *aliases.split()]}
            ),
            None,
        )
        if match:
            slug = match["slug"]
        if slug in courses:
            prior = courses[slug]
            courses[slug] = {
                **prior,
                "aliases": list(dict.fromkeys([*prior["aliases"], name, *aliases.split()])),
            }
        else:
            courses[slug] = {
                "slug": slug,
                "name": name,
                "category": category,
                "aliases": aliases.split(),
                "pinyin": pinyin,
                "initials": initials,
                "description": f"{name}课程复习资料。",
            }
    return courses


def course_match(text, courses):
    evidence = normalize(text)
    matches = []
    for slug, c in courses.items():
        for name in [c["name"], *c["aliases"], c["pinyin"], slug]:
            token = normalize(name)
            if not token:
                continue
            if token.isascii() and len(token) <= 3:
                found = re.search(r"(?<![a-z])" + re.escape(token) + r"(?![a-z])", evidence)
            else:
                found = token in evidence
            if found:
                matches.append((slug, token))
    # A longer course name can include another alias, e.g. 数字电路 / 电路.
    found = {
        slug
        for slug, token in matches
        if not any(token != other and token in other for _, other in matches)
    }
    return found


def kind_match(text):
    return next(
        (kind for kind, words in TYPES.items() if any(w in text.lower() for w in words)), None
    )


def title_for(c, kind, year):
    return f"{c['name']} {str(year) + ' 年 ' if year else ''}{kind}"


def safe_title(value):
    if (
        not value.strip()
        or len(value) > 80
        or not value.isprintable()
        or UNSAFE_TITLE.search(unicodedata.normalize("NFKC", value))
        or INJECTION.search(value)
    ):
        raise ValueError("标题含敏感或非法字符，须使用简短公开标题")
    return value.strip()


def topic_id(slug, kind, year, subject):
    payload = f"{slug}|{kind}|{year}|{normalize(subject)}"
    return "mat-" + hashlib.sha256(payload.encode()).hexdigest()[:24]


def classify(relative: Path, evidence: Evidence, courses, threshold=0.7):
    name = str(relative.with_suffix(""))
    matches = course_match(name, courses) or course_match(evidence.text, courses)
    slug = next(iter(matches)) if len(matches) == 1 else None
    kind = kind_match(relative.stem) or kind_match(name) or kind_match(evidence.text)
    years = set(YEAR.findall(name)) or set(YEAR.findall(evidence.text))
    year = int(next(iter(years))) if len(years) == 1 else None
    warning = evidence.warning
    if INJECTION.search(name) or re.search(
        r"保密|机密|禁止外传|内部专用|不得外传", name + evidence.text
    ):
        warning = "敏感内容或可疑指令，须人工复核"
    score = (0.55 if slug else 0) + (0.4 if kind else 0)
    if warning:
        score = min(score, 0.5)
    ready = bool(slug and kind and not warning and score >= threshold)
    title = title_for(courses[slug], kind, year) if slug and kind else None
    volume = ""
    if slug == "calculus":
        match = re.search(
            r"(?:高等数学|高数)a?([上下12一二])(?![0-9])", normalize(YEAR.sub("", name))
        )
        if match:
            volume = "上" if match[1] in "上1一" else "下"
            if title:
                title = title.replace("高等数学", f"高等数学（{volume}）")
    sample = "[示例]" in name or "【示例】" in name
    # Disambiguate named topics; strip common revision markers before hashing.
    subject = re.sub(
        r"(?:v(?:er)?\s*\d+(?:\.\d+)*|第[一二三四五六七八九十\d]+版|"
        r"修订版?|更新版?|新版|最终版|最新版|完整版|改版)",
        "",
        relative.stem,
        flags=re.IGNORECASE,
    )
    subject = normalize(YEAR.sub("", subject)).replace("[示例]", "").replace("【示例】", "")
    if volume:
        subject = re.sub(r"(?:高等数学|高数)a?[上下12一二]", "", subject)
    if slug:
        c = courses[slug]
        for word in sorted(
            [c["name"], *c["aliases"], slug, *TYPES.get(kind, ())], key=len, reverse=True
        ):
            subject = subject.replace(normalize(word), "")
    concepts = [word for word in CONCEPTS if word in name or word in evidence.text][:4]
    description = (
        describe(courses[slug], kind, year, concepts)
        if slug and kind
        else {"keywords": concepts, "summary": "资料待人工分类。"}
    )
    return {
        **description,
        "concepts": concepts,
        "generic_topic": not subject,
        "course": slug,
        "type": kind,
        "year": year,
        "title": title,
        "confidence": round(score, 2),
        "warning": warning or ("" if ready else "课程、类型或置信度不足"),
        "blocked": evidence.blocked,
        "ready": ready,
        "sample": sample,
        "topic": topic_id(slug, kind, year, ("示例" if sample else "") + volume + subject),
    }
