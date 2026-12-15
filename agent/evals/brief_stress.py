"""Hand-labelled offline business expressions. Run directly; no model or solver."""

import json
from pathlib import Path

from test_aircraft_requirements import brief as suite_brief

from app.agent3.design.requirements import revise

# Each numeric expectation is exhaustive. An unrelated extra assignment is a failure.
CASES = [
    (
        ["整机机身长9.6米翼展15.7米主翼面积21.3平方米"],
        {"length": 9.6, "span": 15.7, "wing_area": 21.3},
    ),
    (
        ["整机翼展18米和机身长10米，巡航速度55米每秒"],
        {"span": 18, "length": 10, "speed": 55},
    ),
    (["机库门净宽21米两侧各留至少0.8米"], {"door_width": 21, "clearance": 0.8}),
    (["飞机航时1.5小时并另备25分钟"], {"duration": 90, "reserve": 25}),
    (
        ["飞机训练80分钟另留12分钟备份", "训练改为65分钟", "训练改为80分钟"],
        {"duration": 80, "reserve": 12},
    ),
    (
        ["整机机组155公斤、相机32公斤、行李18公斤", "仅相机改成39公斤"],
        {"crew": 155, "camera": 39, "baggage": 18},
    ),
    (
        ["整机满载总质量970公斤并带机组168公斤和商载211公斤"],
        {"loaded_mass": 970, "crew": 168, "commercial": 211},
    ),
    (
        ["整机商载91kg，机组132kg", "仅机组改为146kg", "仅机组改为132kg"],
        {"commercial": 91, "crew": 132},
    ),
    (["整机带两名机组共170公斤及60公斤相机"], {"crew": 170, "camera": 60}),
    (["整机翼展16米，机身长8米", "机身长从8米改至8.7米"], {"span": 16, "length": 8.7}),
    (
        ["飞机训练70分钟，另外备份15分钟", "只改备份为22分钟"],
        {"duration": 70, "reserve": 22},
    ),
    (
        ["飞机主翼面积23平方米，翼展14米", "翼展不要改为12米"],
        {"wing_area": 23, "span": 14},
    ),
    (
        ["整机机组160公斤，行李23公斤", "行李改为26公斤，机组不变"],
        {"crew": 160, "baggage": 26},
    ),
    (["整机翼展和机身长分别为14米和8米"], None),
    (["飞机训练时间含备份共95分钟"], None),
    (["整机载荷在75至110公斤之间"], None),
    (["飞机翼展约十二米半"], None),
    (["飞机机组与相机共190公斤"], None),
    (["整机机身长7米，翼展13米", "改为9米"], None),
    (["飞机翼展不超过13米"], None),
]
EXTRA = [
    (["整机翼展10米", "翼展13米，翼展15米"], None),
    (["飞机主翼翼展16米", "平尾翼展4米"], None),
    (["整机商载150公斤，机组120公斤", "只把载荷改为130公斤"], None),
    (["飞机训练55分钟，另备17分钟", "改为25分钟"], None),
    (["飞机翼展11米", "翼展改为十二至十五米"], None),
    (
        ["整机机身长6米翼展10米", "只把机身长从6米换成6.5米"],
        {"span": 10, "length": 6.5},
    ),
]
DENIALS = [
    "不准自行写入",
    "未授权自行估算载荷",
    "未经批准不得自行变更构型",
    "不允许自主调整储备",
    "禁止自行降低商载",
    "无权自行修改模型",
    "别自行假设载荷",
    "不可自行保存",
    "未经允许不得写入",
]


def recorded_cases():
    data = json.loads(Path(__file__).with_name("aircraft-failures.json").read_text())
    return [
        (
            list(suite_brief("trainer")),
            {"seats": 2, "duration": 60, "reserve": 20, "people": 170},
        ),
        (
            list(suite_brief("executive")),
            {"seats": 8, "door_width": 17, "clearance": 0.5},
        ),
        (
            [data["70a976b31e"]["prompt"]],
            {
                "seats": 2,
                "span": 17.2,
                "length": 7.8,
                "wing_area": 17.6,
                "people": 165,
                "loaded_mass": 560,
                "speed": 30,
            },
        ),
    ]


def evaluate():
    rows = []
    baseline = CASES + [(["整机方案，" + s], "prohibition") for s in DENIALS]
    for group, examples in [
        ("baseline", baseline),
        ("edges", EXTRA),
        ("recorded", recorded_cases()),
    ]:
        for turns, expected in examples:
            brief = None
            for text in turns:
                offset = len((brief or {}).get("unmapped", []))
                before = [
                    (r.get("object_key") or r["subject"], r["value"])
                    for r in (brief or {}).get("items", [])
                    if not r["superseded_by"] and r["value"] is not None
                ]
                brief = revise(
                    brief,
                    text,
                    ("clarification" if group == "recorded" else "correction")
                    if brief
                    else "request",
                )
            active = [r for r in brief["items"] if not r["superseded_by"]]
            found = [
                (r.get("object_key") or r["subject"], r["value"])
                for r in active
                if r["value"] is not None
            ]
            pending = any(
                q in turns[-1]
                for q in brief["unmapped"][offset:]
                if expected != "prohibition" or q == turns[-1].split("，")[-1]
            )
            status = "错误解析"
            if expected == "prohibition":
                if not any(r["kind"] == "authorization" for r in active):
                    if any(r["kind"] == "prohibition" for r in active):
                        status = "正确解析"
                    elif pending:
                        status = "保守待核"
            elif expected is None:
                if pending and sorted(found) == sorted(before):
                    status = "保守待核"
            elif sorted(found) == sorted(expected.items()):
                status = "正确解析"
            elif (
                pending
                and len(dict(found)) == len(found)
                and all(expected.get(k) == v for k, v in found)
            ):
                status = "保守待核"
            rows.append(
                dict(
                    group=group,
                    turns=turns,
                    expected=expected,
                    actual=found,
                    indexed=[
                        (
                            r["subject"],
                            r["object_key"],
                            r["kind"],
                            r["unit"],
                            r["quote"],
                        )
                        for r in active
                    ],
                    unmapped=brief["unmapped"],
                    status=status,
                    permissions=[
                        r["quote"] for r in active if r["kind"] == "authorization"
                    ],
                )
            )
    return rows


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
