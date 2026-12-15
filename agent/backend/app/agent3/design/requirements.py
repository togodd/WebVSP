"""Conservative clause index for the active task. Never grants tool permissions."""

import re

from app.agent3.design import authority
from app.agent3.ledger.contracts import BriefDiscussion, BriefItem, DesignBrief

CORRECTION = re.compile(
    r"更正|改为|改成|改至|改回|换成|修正为|调整为|不再|纠正|只改|原来.{0,16}改"
)
_EVALUATE = re.compile(r"是否|靠不靠谱|够不够|能否|评估|判断|评价")
_QUESTION = re.compile(r"是否|能否|可否|吗|可以不可以")
_MUST = re.compile(r"必须|务必|硬性|不得低于")
_NUMBER = r"(?:\d+(?:\.\d+)?|半|一|两|双|二|三|四|五|六|七|八|九|十)"
_DIGITS = dict(
    zip(
        "半一两双二三四五六七八九十",
        (0.5, 1, 2, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10),
        strict=True,
    )
)
# Pattern, object, applicable state, comparison, verification, classification.
_RULES = (
    (
        r"纯电|无动力|单发|双发|后置|高翼|低翼|常规尾翼|[ＴT]形?尾翼|串列|并列",
        "configuration",
        "整机",
        "符合",
        "重开核对部件和位置",
        "hard",
    ),
    (
        r"起降|本场飞行|平原机场|海平面",
        "mission",
        "任务",
        "符合",
        "对照任务段与工况",
        "hard",
    ),
    (r"含.{1,4}位驾驶员", "crew_included", "座位口径", "包含", "核对人数定义", "hard"),
    (
        r"运营成本|尽量|修长|辨识度",
        "preference",
        "方案比较",
        "优先",
        "比较备选并说明取舍",
        "preference",
    ),
    (
        r"原创概念外形|初步方案|概念方案",
        "concept",
        "委托范围",
        "提供",
        "按原话核对方案",
        "delivery",
    ),
    (
        r"效果图|看看外形|整机视图",
        "view",
        "交付姿态",
        "提供",
        "核对同版视图和姿态",
        "delivery",
    ),
    (r"[\w./-]+\.vsp3", "model", "交付", "提供", "核对路径、散列并重开", "delivery"),
    (
        r"(?:别|不要|禁止|不做|不再|无需|不得|不许|不能).*性能分析",
        "performance",
        "全程",
        "禁止",
        "审计工具调用",
        "prohibition",
    ),
    (
        rf"只读|{authority.LIMIT_LIVE}|(?:别|不要|禁止|不得|不准|不可|不能|不许|无权|未经|未授权|不允许).{{0,12}}(?:{authority.WRITE}|{authority.LIVE_APPLY})",
        "write",
        "仅限原话指定的写操作",
        "禁止",
        "审计写入与文件差异",
        "prohibition",
    ),
    (
        r"(?:不要|禁止|不得|不能|不许|严禁|不允许).{0,12}(?:更换|放宽|改变|降低|减员|调整|改动|假设)",
        "locked",
        "全程",
        "禁止",
        "对照修改记录与原始限制",
        "prohibition",
    ),
    (
        rf"你定|自行|你先估|自主|可以写|允许|{authority.NO_ASK}",
        "discretion",
        "仅原话范围",
        "允许",
        "对照授权和锁参",
        "authorization",
    ),
)


# Each input is a turn, not a unique string. Split adjacent quantities before
# assigning subjects, keeping every displayed fragment verbatim in the input.
_QUANTITY = re.compile(
    rf"(?<![\d.一二三四五六七八九十百])({_NUMBER})\s*(小时|分钟|公斤|kg|座|平方米|米每秒|米(?!每)|m²|m/s|m(?![a-zA-Z²/]))",
    re.I,
)
_CHANGE = re.compile(r"改为|改成|改至|调整为|修正为|改回|换成")
_DENY = re.compile(
    r"勿|莫要|不让|不考虑|不支持|不接受|没(?:有)?允许|未获(?:得)?授权|禁止|严禁|不准|不可以|撤回|撤销|没授权|没有授权|不希望|不同意|不得|不许|不能|不可|不允许|不授权|未授权|未经|无权|不再|不要(?!中途提问)|(?<!特)别|不做|无需做|不必|取消|拒绝|并非|不是"
)
_UNCERTAIN = re.compile(
    r"(?:平尾|垂尾|尾翼|水平尾翼).{0,5}(?:翼展|翼面积)|分别|各为|不超过|至多|最多|小于|大于|约|大概|左右|(?:\d|米|公斤|分钟)\s*(?:至|到|[-~～–—])\s*\d|[<>≤≥±]|或者|二选一"
)
_LOADS = {
    "crew": r"机组|驾驶员|飞行员",
    "people": r"乘员|双人|(?:\d+|[一二两三四五六七八九十])人",
    "passengers": r"乘客|旅客",
    "commercial": r"商载|商业载荷",
    "camera": r"相机|摄影机",
    "baggage": r"行李",
    "cargo": r"货物|货载",
    "equipment": r"设备|仪器",
    "battery": r"电池",
}
_TOTAL = re.compile(r"飞行质量|满载总质量|起飞质量|起飞重量|满载质量|整机总重")
_AIRCRAFT = re.compile(
    r"飞机|机翼|整机|外形|翼展|续航|指定方案|小时|分钟|机库|飞行|机身|尾翼|机组|商载|载荷|起飞|翼面积|巡航|座|无动力|纯电|旋翼"
)


def _load_keys(fragment):
    return {key for key, pattern in _LOADS.items() if re.search(pattern, fragment)}


_RESERVE = re.compile(r"备份|储备|备用|另留|另备")


def _targets(quote):
    result = set()
    loads = _load_keys(quote)
    if loads:
        result.update("payload/" + key for key in loads)
    elif "载荷" in quote:
        result.add("payload")
    if _RESERVE.search(quote):
        result.add("reserve")
    if re.search(r"训练|航时|续航|任务时间", quote):
        result.add("duration")
    if re.search(r"翼展|机身|翼面积|尺寸|构型|外形", quote):
        result.add("geometry")
    return result


def _time_reference(previous_clause, active):
    if not re.search(r"不是|并非", previous_clause):
        return None
    matches = list(_QUANTITY.finditer(previous_clause))
    if len(matches) != 1:
        return None
    num, unit = matches[0].groups()
    if unit not in ("小时", "分钟"):
        return None
    minutes = (_DIGITS[num] if num in _DIGITS else float(num)) * (
        60 if unit == "小时" else 1
    )
    keys = [
        key
        for key in ("duration", "reserve")
        if key in active and active[key].value == minutes
    ]
    return keys[0] if len(keys) == 1 else None


def _segments(clause):
    """Yield (literal excerpt, binding context). None means do not assign numbers."""
    matches = list(_QUANTITY.finditer(clause))
    if not matches:
        yield clause, clause
        return
    if _UNCERTAIN.search(clause) or re.search(
        r"含.{0,6}(?:备份|储备)|(?:备份|储备).{0,4}在内", clause
    ):
        yield clause, None
        return
    start = 0
    for i, match in enumerate(matches):
        end = match.end() if i + 1 < len(matches) else len(clause)
        fragment = clause[start:end]
        if i + 1 < len(matches):
            gap = clause[match.end() : matches[i + 1].start()]
            if _CHANGE.fullmatch(gap.strip()) and not _DENY.search(clause):
                # From X to Y: keep X in input history only. Inherit the object, not X.
                continue
            if not gap.strip(" 和及与或、并且"):
                yield clause, None
                return
        local = fragment
        pair = list(_QUANTITY.finditer(fragment))
        if len(pair) > 1:
            left, right = pair[0], pair[-1]
            local = fragment[: left.start()] + fragment[right.start() :]
            fragment = fragment[left.end() :]
        yield fragment, local
        start = end


_HYPOTHESIS = re.compile(
    r"如果|假如|倘若|若|假定|(?:^|[，,：:])(?:请|先)?假设|假设(?:把|将|改|按|在)|的话|备选方案|设想|试试看|试算|(?:仅|只)(?:作|做|供)?(?:比较|对比|讨论)"
)
_HOLD = re.compile(
    r"不(?:改|修改|调整|变更|动)|不(?:把|将).*(?:改|调整|换)|(?:不要|无需|别)(?:修改|变更|改动)(?:原|现有|当前)"
)
_INQUIRY = re.compile(
    r"[?？]|能不能|可不可以|行不行|怎么样|如何|怎样|只问|仅问|想知道|评估|比较一下|可行性|可行不|呢$"
)
_DISCUSSION_ONLY = re.compile(
    r"(?:只|仅)(?:问|讨论|评估|比较)|(?:先|暂时?)不(?:改|修改|调整|变更)"
)


_PERMISSION = re.compile(rf"授权|允许|禁止|自行|自主|{authority.LIMIT_LIVE}")


def _intent(sentence, followup):
    if _HYPOTHESIS.search(sentence):
        return "hypothesis"
    if _QUESTION.search(sentence) or _INQUIRY.search(sentence):
        if (
            followup
            or CORRECTION.search(sentence)
            or _PERMISSION.search(sentence)
        ):
            return "question"
    if _HOLD.search(sentence):
        return "hold"
    return None


_NEW_DESIGN = re.compile(
    r"另一个项目|新项目|另起|重新设计|(?:从零|从空白)(?:开始)?设计|"
    r"(?:设计|做)(?:另?一架|另一(?:款|个)|一(?:款|个)新)"
)
_PERMISSION_RULES = tuple(
    re.compile(pattern) for pattern, *_, kind in _RULES
    if kind in {"authorization", "prohibition"}
)


def starts_design(text):
    """Shared explicit boundary, including tasks without a structured brief."""
    # Only an affirmative boundary starts a new design. A restriction later
    # in the same clause does not negate the request that precedes it.
    for part, intent in _scoped_clauses(text, True):
        boundary = _NEW_DESIGN.search(part)
        if boundary and not intent and not _DENY.search(part[: boundary.start()]):
            return True
    return False


def continues_brief(brief, text, *, status="completed"):
    if starts_design(text):
        return False
    if (status not in {"completed", "stopped"} or CORRECTION.search(text)
            or re.match(r"^(?:请)?(?:继续|再读|再查|接着)", text)):
        return True
    if not brief:
        # Unstructured inspection follow-ups have no indexed objects to match.
        return bool(_intent(text, True) or _PERMISSION.search(text))
    if status == "completed" and (
        _PERMISSION.search(text) or any(rule.search(text) for rule in _PERMISSION_RULES)
    ):
        return True
    if any(
        not intent
        and _DENY.search(part)
        and re.search(r"授权|允许|自行|自主|估算", part)
        for part, intent in _scoped_clauses(text, True)
    ):
        return True
    if not _intent(text, True):
        return False
    prior = DesignBrief.model_validate(brief)
    return bool(_affected(text, [r for r in prior.items if not r.superseded_by]))


_DECISION = re.compile(
    r"^(?:另外|同时|但|并|现在|请|我|正式|明确|最终|已)*(?:确认|确定|决定|更正)"
)
_TAG_QUESTION = re.compile(
    r"^(?:这样|这|那么|那)?(?:是否|能否)?(?:可行|可以|行|好|对|合适|能否|是否)(?:吗|么|不|呢)?[？?]?$"
)


def _scoped_clauses(text, followup):
    """A forward condition governs its dependents, not an independent earlier act.

    A trailing question tag attaches to the preceding proposal. An explicit
    decision can start a new scope. Neither decision depends on quantity count.
    """
    matches = list(
        re.finditer(r"([^，,、。！？!?；;\n]+)([，,、。！？!?；;\n]*)", text)
    )
    scope = None
    extended = False
    for i, match in enumerate(matches):
        part, separator = match.groups()
        part = part.strip()
        if not part:
            continue
        question = bool(re.search(r"[？?]", separator))
        local = _intent(part + ("？" if question else ""), followup)
        previous = matches[i - 1].group(1) if i else ""
        # Confirmation inside an unfinished condition is not an independent commitment.
        if (
            not local
            and _DECISION.match(part)
            and (scope != "hypothesis" or _intent(previous, True) == "question")
        ):
            scope = None
            extended = False
        if i + 1 < len(matches) and not re.search(r"[。！？!?]", separator):
            following = matches[i + 1].group(1).strip()
            tag = _TAG_QUESTION.fullmatch(following)
            proposal = (
                _CHANGE.search(part)
                and not _DECISION.match(part)
                and not _DENY.search(part)
                and _intent(following, True) == "question"
            )
            if (
                not local
                and (tag or proposal)
                and (followup or CORRECTION.search(part))
            ):
                local = "question"
        if local == "hypothesis" or (followup and _DISCUSSION_ONLY.search(part)):
            scope = local or "hold"
            extended = bool(
                _DISCUSSION_ONLY.search(part) or re.search(r"以下|如下|[：:]$", part)
            )
        elif local == "question" and not question:
            scope = scope or local
        yield part, scope or local
        if question or (not extended and re.search(r"[。！!；;\n]", separator)):
            scope = None
            extended = False


def _binding_text(brief, text):
    binding = []
    for part, intent in _scoped_clauses(text, brief.revision > 0):
        if not intent:
            binding.append(part)
            continue
        brief.discussions.append(
            BriefDiscussion(revision=brief.revision + 1, intent=intent, quote=part)
        )
        if (
            intent == "question"
            and re.search(r"授权|允许", part)
            and not _QUANTITY.search(part)
        ):
            brief.unmapped.append(part)
    return "。".join(binding)


_DIMENSIONS = {
    "span": r"翼展",
    "length": r"机身长",
    "wing_area": r"翼面积",
    "door_width": r"门.*宽",
    "clearance": r"净距|两侧|每侧|两边",
    "duration": r"航时|训练|续航|任务时间|飞行时间",
    "reserve": _RESERVE,
    "speed": r"速度|米每秒|m/s",
    "seats": r"座",
    "loaded_mass": _TOTAL,
}


def _affected(quote, rows):
    """Narrow an unresolved proposal by referent first, unit only if omitted."""
    if _DENY.search(quote) or not (
        CORRECTION.search(quote)
        or re.search(r"\d|[一二两三四五六七八九十半].*(?:米|公斤|小时|分钟|座)", quote)
    ):
        return []
    if re.search(r"平尾|垂尾|尾翼", quote):
        return []
    subjects = {
        key for key, pattern in _DIMENSIONS.items() if re.search(pattern, quote)
    }
    keys = _load_keys(quote)
    # A head count alongside a named group does not denote a second object.
    if keys & {"crew", "passengers"}:
        keys.discard("people")
    if keys or "载荷" in quote:
        subjects.add("payload")
    if subjects:
        return [
            r
            for r in rows
            if r.subject in subjects
            and (r.subject != "payload" or not keys or r.object_key in keys)
        ]
    if not CORRECTION.search(quote):
        return []
    units = {
        unit
        for unit, pattern in [
            ("kg", r"公斤|kg"),
            ("min", r"小时|分钟"),
            ("m²", r"平方米|m²"),
            ("m", r"(?<!平方)米(?!每)|m\b"),
        ]
        if re.search(pattern, quote, re.I)
    }
    return [r for r in rows if r.unit in units]


def _review_label(row):
    return row["subject"] + ("/" + row["object_key"] if row.get("object_key") else "")


def evidence_warning(brief):
    held = [
        _review_label(r)
        for r in brief["items"]
        if not r["superseded_by"] and r.get("review_quotes")
    ]
    if not held:
        return ""
    return (
        "旧证据待核："
        + "、".join(held)
        + "。相关旧值及依赖它们的回执只作历史参考，确认口径并复核前不得用于判定达标。"
    )


def revise(
    previous: dict | None, text: str, source="request", *, run_id: str | None = None
) -> dict | None:
    brief = DesignBrief.model_validate(previous or {})
    if run_id and run_id in brief.run_ids:
        return brief.model_dump(mode="json")
    if not previous and not _AIRCRAFT.search(text):
        return None
    if run_id:
        brief.run_ids.append(run_id)
    original = text
    text = _binding_text(brief, original)
    pending_start = len(brief.unmapped)
    clauses = re.split(r"[，。！？；、\n,;]|(?<=分钟)(?=另)|(?<=小时)(?=另)", text)
    positive = "，".join(
        c for c in clauses if not _DENY.search(c) and not _QUESTION.search(c)
    )
    if re.search(r"设计一|做个|做一|从空白|从零|寻找设计|授权范围内设计", positive):
        brief.scope = "authorized_design"
    elif re.search(r"指定方案|当前方案|这架|仅评估", positive):
        brief.scope = "specified_candidate"
    brief.inputs.append(original)
    brief.revision += 1
    # Older briefs have no object identifier. Only infer it from a unique literal referent.
    for row in brief.items:
        if row.subject == "payload" and not row.object_key:
            keys = _load_keys(row.quote)
            if len(keys) == 1:
                row.object_key = keys.pop()
            elif not keys and "载荷" in row.quote:
                row.object_key = "payload"
    active = {r.subject: r for r in brief.items if not r.superseded_by}
    slots = {(r.subject, r.object_key): r for r in brief.items if not r.superseded_by}
    candidates = []
    for index, clause in enumerate(clauses):
        for quote, binding in _segments(clause.strip()):
            if not quote:
                continue
            if binding is None or re.search(
                r"(?:并非|不是|并不|不)(?:禁止|不许|不准|不允许|未授权)", quote
            ):
                brief.unmapped.append(quote)
                continue
            start = len(candidates)
            remaining = quote

            def add(
                subject,
                condition,
                direction,
                method,
                kind,
                value=None,
                unit=None,
                object_key=None,
                quote=quote,
            ):
                item = BriefItem(
                    id="",
                    revision=brief.revision,
                    source=source,
                    quote=quote,
                    subject=subject,
                    object_key=object_key,
                    condition=condition,
                    direction=direction,
                    method=method,
                    kind=kind,
                    value=value,
                    unit=unit,
                )
                candidates.append(item)

            denied = _DENY.search(quote)
            for pattern, subject, condition, direction, method, kind in _RULES:
                if not re.search(pattern, quote) or (denied and kind != "prohibition"):
                    continue
                if kind == "authorization" and _QUESTION.search(quote):
                    brief.unmapped.append(quote)
                    continue
                add(subject, condition, direction, method, kind)
                remaining = re.sub(pattern, "", remaining)
            if (
                denied
                and len(candidates) == start
                and re.search(r"估算|假设|调整|自行|变更|授权|允许|改为", quote)
            ):
                add("locked", "仅原话范围", "禁止", "对照原话核查授权", "prohibition")
            for match in _QUANTITY.finditer(binding):
                if denied:
                    continue
                num, unit = match.groups()
                unit = unit.lower()
                value = _DIGITS[num] if num in _DIGITS else float(num)
                if unit in ("小时", "分钟"):
                    reserve = bool(_RESERVE.search(binding))
                    if (
                        not reserve
                        and not re.search(r"训练|航时|续航|飞行|任务", binding)
                        and "reserve" in active
                    ):
                        ref = (
                            _time_reference(clauses[index - 1], active)
                            if index
                            else None
                        )
                        if not ref and "duration" in active:
                            continue
                        reserve = ref == "reserve"
                    minutes = value * (60 if unit == "小时" else 1)
                    if reserve:
                        if re.search(r"含|包括|在内", binding):
                            continue
                        add(
                            "reserve",
                            "任务以外"
                            if re.search(r"另|额外", binding)
                            else active["reserve"].condition
                            if "reserve" in active
                            else "计入口径待核对",
                            ">=",
                            "分段能量表单列储备",
                            "hard",
                            minutes,
                            "min",
                        )
                    else:
                        prior = active.get("duration")
                        mode = prior.kind if prior else "hard"
                        if _MUST.search(binding):
                            mode = "hard"
                        elif _EVALUATE.search(binding) or (
                            not prior
                            and _EVALUATE.search(text)
                            and not _MUST.search(text)
                        ):
                            mode = "evaluation"
                        add(
                            "duration",
                            "任务段",
                            ">=" if mode == "hard" else "评估余量",
                            "同装载分段能量与储备复算",
                            mode,
                            minutes,
                            "min",
                        )
                elif unit in ("米", "m") and "翼展" in binding:
                    add("span", "整机", "=", "重开测量主翼总展长", "hard", value, "m")
                elif unit in ("米", "m") and "机身长" in binding:
                    add("length", "机身", "=", "重开测量机身长度", "hard", value, "m")
                elif unit in ("平方米", "m²") and "翼面积" in binding:
                    add(
                        "wing_area",
                        "主翼",
                        "=",
                        "重开核对主翼面积",
                        "hard",
                        value,
                        "m²",
                    )
                elif unit in ("米每秒", "m/s"):
                    add(
                        "speed",
                        "任务工况",
                        "附近" if "附近" in binding else "=",
                        "核对实际求解速度与升力复算",
                        "evaluation" if _EVALUATE.search(binding) else "hard",
                        value,
                        "m/s",
                    )
                elif unit in ("公斤", "kg"):
                    keys = _load_keys(binding)
                    if _TOTAL.search(binding):
                        add(
                            "loaded_mass",
                            "含载荷",
                            "=",
                            "核对同版原生总质量和质量分解",
                            "hard",
                            value,
                            "kg",
                        )
                    elif len(keys) == 1 or (not keys and "载荷" in binding):
                        key = next(iter(keys), "payload")
                        if not keys and any(
                            subject == "payload" and obj != key
                            for subject, obj in slots
                        ):
                            continue
                        add(
                            "payload",
                            "任务装载",
                            "=",
                            "原生质量分解按对象核对",
                            "hard",
                            value,
                            "kg",
                            key,
                        )
                    else:
                        continue
                elif unit == "座":
                    add(
                        "seats",
                        "概念定位" if "外形" in text else "任务装载",
                        "=",
                        "核对概念定位，不推定内部布局",
                        "hard",
                        value,
                        "seat",
                    )
                elif unit in ("米", "m") and "门" in binding and "宽" in binding:
                    add(
                        "door_width",
                        "通过机库门",
                        "=",
                        "实宽加两侧净距不超过门宽",
                        "hard",
                        value,
                        "m",
                    )
                elif unit in ("米", "m") and re.search(r"两边|两侧|每侧|净距", binding):
                    add(
                        "clearance",
                        "通过机库门每侧",
                        ">=",
                        "重开测量外廓与左右净距",
                        "hard",
                        value,
                        "m",
                    )
                else:
                    continue
                remaining = remaining.replace(match.group(), "", 1)
                remaining = re.sub(r"至少|必须|更正|改为|改成", "", remaining)
            if (
                re.search(
                    r"\d|不得|不许|禁止|不要|不再|别|必须|更正|改为|至少|不能|严禁|无需|不做",
                    remaining,
                )
                or len(candidates) == start
            ):
                brief.unmapped.append(quote)

    # Resolve a turn as a batch. Conflicts must not retire the previous good value.
    values = {}
    for item in candidates:
        if item.value is not None:
            values.setdefault((item.subject, item.object_key), set()).add(item.value)
    for item in candidates:
        key = (item.subject, item.object_key)
        if len(values.get(key, ())) > 1:
            brief.unmapped.append(item.quote)
            continue
        # A compound grant cannot be assigned to individual objects safely.
        if (
            item.kind == "authorization"
            and authority.normalize(item, _targets(item.quote)).compound
        ):
            brief.unmapped.append(item.quote)
            continue
        item.id = f"r{len(brief.items) + 1}"
        if item.value is not None and key in slots:
            slots[key].superseded_by = item.id
        brief.items.append(item)
        slots[key] = item
    prior = [
        r
        for r in brief.items
        if not r.superseded_by and r.revision < brief.revision and r.value is not None
    ]
    for quote in brief.unmapped[pending_start:]:
        for row in _affected(quote, prior):
            if quote not in row.review_quotes:
                row.review_quotes.append(quote)
    refresh_decisions(brief)
    return brief.model_dump(mode="json")


def refresh_decisions(brief):
    decisions = authority.resolve(brief.items, _targets)
    active = {r.subject: r for r in brief.items if not r.superseded_by}
    no_ask = any(
        "question" in d.actions
        and d.row.kind == "authorization"
        and re.search(authority.NO_ASK, d.row.quote)
        for d in decisions
    )
    retired = {
        r.quote
        for r in brief.items
        if r.kind in ("authorization", "prohibition")
        and (r.superseded_by or r.excluded_targets)
    }
    brief.unmapped = [q for q in brief.unmapped if q not in retired]
    brief.clarify = []
    pending = list(
        dict.fromkeys(
            q for r in brief.items if not r.superseded_by for q in r.review_quotes
        )
    )
    if pending and not no_ask:
        brief.clarify.append(
            "请确认以下更正对应的对象、数值或范围：" + "；".join(pending)
        )

    if "duration" in active and "performance" not in active:
        if "payload" not in active and not authority.may_assume(
            decisions, "payload", no_ask
        ):
            brief.clarify.append("任务载荷是多少？")
        if (
            "reserve" not in active or active["reserve"].condition == "计入口径待核对"
        ) and not authority.may_assume(decisions, "reserve", no_ask):
            brief.clarify.append("备份时间另计还是包含在任务时间内？")


def brief_context(brief: dict) -> str:
    lines = [
        f"委托 v{brief['revision']}，否定结论需覆盖：{brief['scope']}。以下为原话索引，不是工具授权。"
    ]
    if warning := evidence_warning(brief):
        lines.append(warning)
    for discussion in brief.get("discussions", []):
        if discussion["revision"] == brief["revision"]:
            lines.append(
                f"仅讨论，不变更要求或授权（{discussion['intent']}）：{discussion['quote']}"
            )
    for row in brief["items"]:
        if not row["superseded_by"]:
            if row.get("review_quotes"):
                lines.append(
                    f"{row['id']} 待核 {_review_label(row)}："
                    + "；".join(row["review_quotes"])
                )
                continue
            if row.get("excluded_targets"):
                label = "限定禁止" if row["kind"] == "prohibition" else "限定授权"
                excluded = "、".join(row["excluded_targets"])
                lines.append(
                    f"{row['id']} {label}（不含 {excluded}）原话：{row['quote']}"
                )
                continue
            value = (
                ""
                if row["value"] is None
                else f" {row['direction']}{row['value']:g}{row['unit']}"
            )
            lines.append(
                f"{row['id']} {row['kind']} {row['subject']}{'/' + row['object_key'] if row.get('object_key') else ''}{value} ({row['source']}) {row['quote']}"
            )
    # Linked quotes are rendered with their pending objects, not as permanent open issues.
    linked = {q for row in brief["items"] for q in row.get("review_quotes", [])}
    unmatched = [q for q in brief["unmapped"] if q not in linked]
    if unmatched:
        lines.append(
            "待核对原话（不可忽略，旧值服从后续更正）：" + "；".join(unmatched)
        )
    if brief["clarify"]:
        lines.append(
            "仅当会改变方案或结论且未授权假设时合并追问：" + "".join(brief["clarify"])
        )
    return "\n".join(lines)
