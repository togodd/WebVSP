"""Project indexed decisions onto disjoint scopes. Not a tool permission check."""

import re
from dataclasses import dataclass

from app.agent3.ledger.contracts import BriefItem

WRITE_OPS = ("保存", "写入", "修改", "替换")
WRITE = "|".join(WRITE_OPS)
LIVE_APPLY = r"应用到|应用至|实时同步|apply live"
# Exclusive delivery scope constrains live application, not candidate production.
PREVIEW_ONLY = r"(?:仅|只)(?:限于?|用于|供|做|允许)?预览"
COPY_ONLY = r"(?:仅|只)(?:限于?|允许)?在(?:冻结|隔离)?副本(?:上|中)?(?:建模|修改|编辑)"
LIMIT_LIVE = rf"(?:{PREVIEW_ONLY}|{COPY_ONLY})"
WITHDRAW = r"撤销|撤回|取消"
CHANGE = r"调整|更改|变更|更换|放宽|改变|降低|减员|改动"
NO_ASK = r"无需提问|不用问|不要中途提问"
_ACTIONS = {
    "estimate": r"(?<!评)估|假设",
    "write": r"写(?!入)|只读",
    "change": CHANGE,
    "question": r"问",
    "performance": r"性能分析",
}


@dataclass
class Decision:
    row: BriefItem
    actions: set[str]
    resources: set[str]
    targets: set[str]

    @property
    def compound(self):
        return len(self.actions) > 1 or len(self.resources) > 1

    def overlaps(self, old):
        if (
            self.resources
            and old.resources
            and self.resources.isdisjoint(old.resources)
        ):
            return False
        if "withdraw" in self.actions:
            return old.row.kind == "authorization"
        if not self.actions.isdisjoint(old.actions):
            return True
        # A read-only restriction covers individual write operations, not vice versa.
        return any(
            "write" in ban.actions
            and ban.row.kind == "prohibition"
            and grant.row.kind == "authorization"
            and grant.actions.intersection(WRITE_OPS)
            for ban, grant in ((self, old), (old, self))
        )

    def can_replace(self, old):
        if old.row.kind != "prohibition":
            return True
        if self.row.kind == "prohibition":
            return self.actions == old.actions and self.resources == old.resources
        return (
            self.row.revision > old.row.revision
            and self.actions == old.actions
            and self.resources == old.resources
            and (not old.targets or bool(self.targets))
            and bool(re.search("允许|可以|授权", self.row.quote))
        )

    def covers(self, target):
        parent = target.partition("/")[0]
        return (
            not self.targets or target in self.targets or parent in self.targets
        ) and not (
            target in self.row.excluded_targets or parent in self.row.excluded_targets
        )

    def subtract(self, winner):
        if winner.targets:
            removed = {
                t
                for t in self.targets | winner.targets
                if self.covers(t) and winner.covers(t)
            }
            if not removed:
                return
            if not self.targets or any(
                self.covers(t) and t not in removed for t in self.targets
            ):
                self.row.excluded_targets = sorted(
                    set(self.row.excluded_targets) | removed
                )
                return
        self.row.superseded_by = winner.row.id


def normalize(row, targets):
    quote = row.quote
    actions = {name for name, pattern in _ACTIONS.items() if re.search(pattern, quote)}
    actions.update(re.findall(WRITE, quote))
    restricted = re.search(LIMIT_LIVE, quote)
    if re.search(LIVE_APPLY, quote) or restricted:
        actions.add("替换")
    resources = {
        name
        for name, pattern in [("script", "脚本|程序"), ("model", "模型|文件")]
        if re.search(pattern, quote)
    }
    if restricted:
        resources.add("model")
    if (
        not actions
        and row.kind == "prohibition"
        and "授权" in quote
        and re.search(WITHDRAW, quote)
    ):
        actions.add("withdraw")
    return Decision(row, actions, resources, targets)


def resolve(items, targets_for):
    """Fold in ledger order. Never reactivate history, including on legacy reads."""
    live = []
    for row in items:
        if row.superseded_by or row.kind not in ("authorization", "prohibition"):
            continue
        new = normalize(row, targets_for(row.quote))
        if not new.actions:
            continue
        for old in live:
            if row.superseded_by:
                break
            if old.row.superseded_by or not new.overlaps(old):
                continue
            if new.can_replace(old):
                old.subtract(new)
            elif row.kind == "authorization":
                # Same-turn contradiction or implicit discretion cannot lift a ban.
                new.subtract(old)
        live.append(new)
    return [d for d in live if not d.row.superseded_by]


def may_assume(decisions, subject, no_ask):
    allowed = no_ask
    for d in decisions:
        if "estimate" not in d.actions:
            continue
        if d.row.kind == "prohibition":
            if d.covers(subject) or any(
                t.startswith(subject + "/") and d.covers(t) for t in d.targets
            ):
                return False
        elif d.covers(subject):
            allowed = True
    return allowed
