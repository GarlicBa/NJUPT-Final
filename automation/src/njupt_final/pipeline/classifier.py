"""Rule-based annotation. Raw names and extracted text never become public metadata."""

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Protocol

from .extractor import INJECTION, SUPPORTED, Evidence

BASIC, CS, EE, OTHER = "公共基础课", "计算机类", "通信与电子类", "其他专业课"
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
    ("physics", "大学物理", BASIC, "daxuewuli", "dxwl", "大物 大物上 大物下"),
    ("physics-lab", "大学物理实验", BASIC, "daxuewulishiyan", "dxwlsy", "物理实验 大物实验"),
    ("english", "大学英语", BASIC, "daxueyingyu", "dxyy", "大英"),
    ("military-theory", "军事理论", BASIC, "junshililun", "jsll", "军理"),
    (
        "ideology-politics",
        "思想政治理论",
        BASIC,
        "sixiangzhengzhililun",
        "sxzzll",
        "思政 近代史 近代史纲要 近现代史 思修 习概",
    ),
    (
        "maogai",
        "毛泽东思想和中国特色社会主义理论体系概论",
        BASIC,
        "maozedongsixianghezhongguoteseshehuizhuyililuntixigailun",
        "mzdsxhzgtsshzylltxgl",
        "毛概",
    ),
    ("mayuan", "马克思主义基本原理", BASIC, "makesizhuyijibenyuanli", "mkszyjbyl", "马原"),
    ("pe", "体育", BASIC, "tiyu", "ty", "体育 体测"),
    ("c-programming", "C 语言程序设计", CS, "cyuyanchengxusheji", "cyycxsj", "C语言 C程序设计"),
    ("java-programming", "Java 程序设计", CS, "javachengxusheji", "javacxsj", "Java Java程序设计 Java课程组"),
    ("data-structures", "数据结构", CS, "shujujiegou", "sjjg", "数构"),
    ("algorithms", "算法分析与设计", CS, "suanfafenxiyusheji", "sffxysj", "算法 算法设计 算法分析"),
    (
        "computer-systems",
        "计算机系统基础",
        CS,
        "jisuanjixitongjichu",
        "jsjxtjc",
        "计算机系统基础I 计系 CSAPP ICS",
    ),
    (
        "computer-organization",
        "计算机组成原理",
        CS,
        "jisuanjizuchengyuanli",
        "jsjzcyl",
        "计组 计算机组成",
    ),
    ("operating-systems", "操作系统", CS, "caozuoxitong", "czxt", "OS"),
    (
        "computer-networks",
        "计算机网络",
        CS,
        "jisuanjiwangluo",
        "jsjwl",
        "计网 计算机网络原理 网络技术与应用 网技",
    ),
    ("databases", "数据库原理", CS, "shujukuyuanli", "sjkyl", "数据库 数据库系统"),
    ("web-development", "Web 开发技术", CS, "webkaifajishu", "wkfjs", "web web双语"),
    (
        "circuits",
        "电路分析基础",
        EE,
        "dianlufenxijichu",
        "dlfxjc",
        "电分 电分A 电分B 电路 电路分析 电路理论",
    ),
    ("analog-electronics", "模拟电子技术", EE, "monidianzijishu", "mndzjs", "模电 模拟电路"),
    (
        "digital-electronics",
        "数字电子技术",
        EE,
        "shuzidianzijishu",
        "szdzjs",
        "数电 数电A 数电B 数字电路 触发器 组合逻辑电路 时序逻辑电路",
    ),
    (
        "ee-lab",
        "电工电子实验",
        EE,
        "diangongdianzishiyan",
        "dgdzsy",
        "电工电子实验1 电工电子实验二 电工电子B 电工电子",
    ),
    (
        "signals-and-systems",
        "信号与系统",
        EE,
        "xinhaoyuxitong",
        "xhyxt",
        "信号 信号与系统A 信号与系统B 信号系统 信系",
    ),
    ("dsp", "数字信号处理", EE, "shuzixinhaochuli", "szxhcl", "DSP 数字信号处理(DSP)"),
    ("communications", "通信原理", EE, "tongxinyuanli", "txyl", "通原"),
    (
        "comm-electronics",
        "通信电子线路",
        EE,
        "tongxindianzixianlu",
        "txdzxl",
        "通电 高频电子线路 高频",
    ),
    ("electromagnetics", "电磁场与电磁波", EE, "diancichangyudiancibo", "dccydcb", "电磁场 电磁波"),
    ("information-theory", "信息论与编码", EE, "xinxilunyubianma", "xxlybm", "信息论"),
    (
        "switching-principles",
        "现代交换原理",
        EE,
        "xiandaijiaohuanyuanli",
        "xdjhyl",
        "交换机 交换原理 现代交换 交换技术与通信网 交换技术",
    ),
    (
        "microcomputer",
        "微机原理与接口技术",
        EE,
        "weijiyuanliyujiekoujishu",
        "wjylyjkjs",
        "微机 微机原理",
    ),
    (
        "mcu",
        "单片机原理及应用",
        EE,
        "danpianjiyuanlijiyingyong",
        "dpjyljyy",
        "单片机 51单片机 STM32",
    ),
    ("engineering-drawing", "工程制图", OTHER, "gongchengzhitu", "gczt", "工图"),
    (
        "innovation-management",
        "创新创业管理",
        OTHER,
        "chuangxinchuangyeguanli",
        "cxcygl",
        "创新创业 双创 创管",
    ),
    ("economics", "经济学原理", OTHER, "jingjixueyuanli", "jjxyl", "经济学"),
    ("management", "管理学", OTHER, "guanlixue", "glx", "管理学原理"),
    ("accounting", "基础会计", OTHER, "jichukuaiji", "jckj", "会计 会计学"),
]

# Distinctive syllabus terms, separate from user-facing course aliases.
TERMS = {
    "calculus": (
        "函数极限",
        "不定积分",
        "多重积分",
        "定积分",
        "微分方程",
        "泰勒公式",
        "无穷级数",
        "偏导数",
    ),
    "linear-algebra": ("行列式", "特征值", "线性方程组", "矩阵运算", "二次型"),
    "probability": ("随机变量", "概率分布", "假设检验", "贝叶斯公式", "数理统计"),
    "physics": ("牛顿运动定律", "刚体转动", "热力学第一定律", "波动光学"),
    "physics-lab": ("迈克耳孙干涉仪", "牛顿环实验", "霍尔效应实验"),
    "english": ("阅读理解", "听力理解", "reading comprehension"),
    "military-theory": ("国防建设", "军事思想", "信息化战争"),
    "ideology-politics": ("辛亥革命", "洋务运动", "思想道德与法治"),
    "maogai": ("毛泽东思想", "新民主主义革命理论"),
    "mayuan": ("辩证唯物主义", "剩余价值理论", "唯物辩证法"),
    "pe": ("体质健康测试", "坐位体前屈"),
    "c-programming": ("指针变量", "结构体变量", "scanf", "printf"),
    "java-programming": ("面向对象", "JVM", "继承", "多态", "异常处理", "Java"),
    "data-structures": ("二叉树", "单链表", "线性表", "顺序表"),
    "algorithms": ("动态规划", "贪心算法", "分治法", "回溯法"),
    "computer-systems": ("机器级表示", "异常控制流", "存储器层次结构", "bomb lab"),
    "computer-organization": ("微程序控制器", "指令周期", "运算器设计"),
    "operating-systems": ("进程调度", "死锁", "页面置换", "进程同步"),
    "computer-networks": ("子网划分", "TCP/IP", "路由选择", "拥塞控制"),
    "databases": ("关系代数", "关系模式", "事务隔离", "SQL查询"),
    "web-development": ("HTML5", "层叠样式表", "JavaScript", "DOM操作"),
    "circuits": ("基尔霍夫", "戴维南", "诺顿定理", "节点电压法", "网孔电流法"),
    "analog-electronics": (
        "运算放大器",
        "差分放大电路",
        "负反馈放大电路",
        "共射放大电路",
        "三极管",
    ),
    "digital-electronics": ("卡诺图", "逻辑门", "逻辑代数", "组合逻辑", "时序逻辑"),
    "ee-lab": ("电工实验", "电子实验", "电工实习"),
    "signals-and-systems": ("傅里叶变换", "拉普拉斯变换", "卷积积分", "冲激响应"),
    "dsp": ("数字滤波器", "离散傅里叶变换", "快速傅里叶变换", "离散时间序列"),
    "communications": ("数字调制", "码间串扰", "误码率", "脉冲编码调制"),
    "comm-electronics": ("高频功率放大器", "谐振功率放大器", "混频器", "谐振放大器"),
    "electromagnetics": ("麦克斯韦方程", "坡印廷矢量", "均匀平面波"),
    "information-theory": ("信息熵", "信源编码", "信道容量", "互信息", "香农定理"),
    "switching-principles": ("程控交换", "时分交换", "交换网络", "七号信令"),
    "microcomputer": ("8086", "8255A", "8259A", "微处理器接口"),
    "mcu": ("MCS-51", "8051", "定时器中断", "单片机中断"),
    "engineering-drawing": ("三视图", "剖视图", "正投影法"),
    "innovation-management": ("商业模式画布", "创业计划书"),
    "economics": ("需求弹性", "边际效用", "供需均衡"),
    "management": ("管理职能", "组织结构设计", "管理幅度"),
    "accounting": ("借贷记账法", "会计分录", "试算平衡"),
}
TYPES = {
    "历年公开试卷": ("试卷", "真题", "a卷", "b卷", "试题", "公开卷", "期末卷", "期末考试卷"),
    "习题及答案": ("练习", "习题", "答案", "题库", "例题", "作业"),
    "复习重点": ("复习重点", "复习提纲", "重点", "考点", "复习", "提纲", "总结"),
    "知识点总结": ("知识点", "归纳", "公式", "思维导图"),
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
    by_name = {normalize(c["name"]): c for c in existing}
    for slug, name, category, pinyin, initials, aliases in COURSES:
        # Keep existing public IDs, descriptions and custom search aliases.
        prior = courses.get(slug)
        if not prior:
            prior = next(
                (
                    by_name[normalize(n)]
                    for n in [name, *aliases.split()]
                    if normalize(n) in by_name
                ),
                {},
            )
        public_slug = prior.get("slug", slug)
        names = [*prior.get("aliases", []), *aliases.split()]
        if prior and prior["name"] != name:
            names.append(prior["name"])
        courses[public_slug] = {
            **prior,
            "slug": public_slug,
            "name": name,
            "category": category,
            "aliases": list(dict.fromkeys(names)),
            "pinyin": pinyin,
            "initials": initials,
            "description": prior.get("description")
            or f"主要内容包括{'、'.join(TERMS[slug][:3])}。",
        }
    return courses


# In a chapter title, these words often describe another course's subject.
BROAD_ALIASES = {"电路", "信号", "网络", "算法", "高频", "通电"}
TERMS_BY_NAME = {name: TERMS[slug] for slug, name, *_ in COURSES}


def course_match(text, courses, *, body=False):
    if not text:
        return set()
    raw = unicodedata.normalize("NFKC", text).lower()
    evidence = normalize(raw)

    def contains(token):
        if token.isdigit():
            return re.search(r"(?<![0-9])" + token + r"(?![0-9])", raw)
        if token.isascii() and len(token) <= 3:
            # Keep boundaries in e.g. "ICS_exam", without matching "physics".
            return re.search(r"(?<![a-z])" + re.escape(token) + r"(?![a-z])", raw)
        if body and token in BROAD_ALIASES:
            # An incidental mention like 请检查网络后重试 is not a course heading.
            return re.search(
                r"(?:^|[\s《【】:\[\](_/\\-])"
                + token
                + r"(?=$|[\s》】:)\d_/\\-]|课程|试卷|试题|真题|练习|习题|复习|笔记|课件|期末)",
                raw,
            )
        return token and token in evidence

    full, names, broad, terms = [], [], [], []
    for slug, c in courses.items():
        name_token = normalize(c["name"])
        if name_token in evidence:
            full.append((slug, name_token))
        for name in [*c["aliases"], c["pinyin"], slug]:
            token = normalize(name)
            if contains(token):
                matches = broad if token in BROAD_ALIASES else names
                matches.append((slug, token))
        for word in TERMS_BY_NAME.get(c["name"], ()):
            token = normalize(word)
            if contains(token):
                terms.append((slug, token))
    # Prefer explicit names, then distinctive terms, then generic abbreviations.
    # Suppress nested matches such as 大学物理 in 大学物理实验.
    matches = full or names or terms or broad
    return {
        slug
        for slug, token in matches
        if not any(token != other and token in other for _, other in matches)
    }


def match_source(relative, text, courses):
    # A labelled folder can contain chapters on a different course's namesake,
    # e.g. 大物下/电磁场.pdf. Prefer the most specific labelled folder.
    for folder in reversed(relative.parent.parts):
        label = normalize(folder)
        exact = {
            slug
            for slug, c in courses.items()
            if any(label == normalize(n) for n in [c["name"], *c["aliases"], slug])
        }
        if exact:
            return exact
    path_match = course_match(str(relative.with_suffix("")), courses)
    if path_match:
        return path_match
    if relative.suffix.lower() == ".zip":
        # The website's 模电 alias "md" must not match a member's .md suffix.
        text = re.sub(r"\.[a-zA-Z0-9]{1,10}$", "", text, flags=re.MULTILINE)
    return course_match(text, courses, body=True)


def kind_match(text):
    text = unicodedata.normalize("NFKC", text).lower()
    return next((kind for kind, words in TYPES.items() if any(w in text for w in words)), None)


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
    fmt = relative.suffix[1:].lower()
    matches = match_source(relative, evidence.text, courses)
    slug = next(iter(matches)) if len(matches) == 1 else None
    kind = kind_match(relative.stem)
    if not kind and fmt in {"ppt", "pptx"}:
        kind = "课程课件"
    kind = kind or kind_match(evidence.text) or kind_match(name)
    if slug and not kind:
        kind = "其他资料"
    years = set(YEAR.findall(name)) or set(YEAR.findall(evidence.text))
    year = int(next(iter(years))) if len(years) == 1 else None
    blocked = evidence.blocked or fmt not in SUPPORTED
    warning = evidence.warning or ("格式受限或内容不安全" if blocked else "")
    if (
        INJECTION.search(name)
        or INJECTION.search(evidence.text)
        or re.search(r"保密|机密|禁止外传|内部专用|不得外传", name + evidence.text)
    ):
        warning = "敏感内容或可疑指令，须人工复核"
    score = 0.4 if kind else 0
    if slug:
        score = 0.8 if kind == "其他资料" else 0.95
    if warning:
        score = min(score, 0.5)
    ready = bool(slug and kind and not warning and score >= threshold)
    title = title_for(courses[slug], kind, year) if slug and kind else None
    volume = ""
    if slug in {"calculus", "physics"}:
        pattern = (
            r"(?:高等数学|高数)a?([上下12一二])(?![0-9])"
            if slug == "calculus"
            else r"(?:大学物理|大物)([上下])"
        )
        match = re.search(pattern, normalize(YEAR.sub("", name)))
        if match:
            volume = "上" if match[1] in "上1一" else "下"
            if title:
                course_name = courses[slug]["name"]
                title = title.replace(course_name, f"{course_name}（{volume}）")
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
        subject = re.sub(pattern, "", subject)
    if slug:
        c = courses[slug]
        for word in sorted(
            [c["name"], *c["aliases"], slug, *TYPES.get(kind, ())], key=len, reverse=True
        ):
            # Different papers and chapter topics must not collapse into one version.
            token = normalize(word)
            if token in {"a卷", "b卷", "触发器", "组合逻辑电路", "时序逻辑电路"}:
                continue
            if token.endswith(("a", "b")) and token + "卷" in subject:
                continue
            subject = subject.replace(token, "")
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
        "blocked": blocked,
        "ready": ready,
        "sample": sample,
        "topic": topic_id(slug, kind, year, ("示例" if sample else "") + volume + subject),
    }
