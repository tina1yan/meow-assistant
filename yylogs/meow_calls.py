"""Cue timing from observed battle events."""
from yylogs.saved_events import SavedEvents
import math

CASTS = {
    "2280001413": "连环地圈  ·  准备二段跳",
    "2280001407": "单猫 · 投满 16 枚转镜",
    "2280001408": "单猫 · 投满 16 枚转镜",
    "2280001409": "双猫 · 先送第一路",
    "2280001415": "算珠点名 · 被点离群",
    "2280001426": "破盾   ·   集中输出",
    "2280001423": "铜镜蒙雾   ·   投 3 枚驱雾",
}


class Calls(SavedEvents):
    def __init__(self):
        super().__init__()
        self.reset_calls()

    def reset_calls(self):
        self.hp = {}
        self.names = {}
        self.cue = ""
        self.until = 0
        self.due = 0
        self.down = ""
        self.down_end = 0
        self.last_cast = 0
        self.circles=0
        self.echo=0
        self.xu_start=0
        self.xu_actor=None
        self.xu_follow=False

    def xu_effect(self, row, stamp):
        if not self.xu_start or stamp < self.xu_start or not self.xu_actor:
            return
        if row.get('targetActorHash') != self.xu_actor:
            return
        no = str(row.get('buffNo'))
        kind = row.get('kind')
        if no in ('1909002', '1900114', '1900117') and kind in ('remove_candidate','remove','scope_lost','unavailable'):
            self.xu_start = 0
            self.xu_follow = False
        elif no == '1900114' and kind in ('apply_candidate','snapshot','update'):
            self.xu_follow = True

    def xu_hint(self, now):
        # First hit 18.03/18.06 s after the actual cast. A later wave is
        # possible only while the same boss is still channelling.
        elapsed = now-self.xu_start
        if not self.xu_start or not 0 <= elapsed < 26.45:
            return ''
        if elapsed <= 18.45:
            if elapsed >= 17.65:
                return '全队高危 · 第一波'
            if elapsed < 2.5 or elapsed >= 10:
                return f'全队高危 · 首波约 {math.ceil(18-elapsed)} 秒'
        elif self.xu_follow:
            left = (22 if elapsed < 22.45 else 26)-elapsed
            if left <= .35:
                return '全队高危 · 追加伤害'
            return f'机制持续 · 下一波约 {math.ceil(left)} 秒'
        return ''

    def miao_hint(self,t):
        # Keep the first ring separate from the later mirror pulses.
        if self.circles and -.25<=t-self.circles<=13:
            first=self.circles+4.25
            again=self.echo+5.15 if self.echo>self.circles else self.circles+10.05
            if t<first-.35:return '首圈约 %d 秒 · 准备二段跳' % math.ceil(first-t)
            if t<=first+.8:return '首圈 · 看圈二段跳'
            if t<again-.4:return '多圈约 %d 秒 · 留好二段跳' % math.ceil(again-t)
            if t<=again+2.1:return '多圈 · 二段跳避重叠'
        return ''

    def health(self, r):
        if r.get("kind") != "member-health" or not r.get("available"):
            return
        key = r.get("actorHash")
        v = r.get("currentHp")
        if not key or type(v) not in (int, float):
            return
        if v == 0 and self.hp.get(key, 0) > 0:
            self.down = (self.names.get(key) or "队友") + "  ·  血量归零"
            self.down_end = (self._parse_ts(r.get("observedAt")) or 0) + 3
        self.hp[key] = v

    def action(self, r):
        if r.get("actionKind") != "cast":
            return
        if r.get("sourceActorName"):
            self.names[r.get("sourceActorHash")] = str(r["sourceActorName"])[:12]
        k = str(r.get("rawSkillId"))
        t = self._parse_ts(r.get("observedAt"))
        if not t:return
        if k == '1850004112' and not r.get('initial') and t > self.xu_start+2:
            self.xu_start=t
            self.xu_actor=r.get('sourceActorHash')
            self.xu_follow=False
        if k=="2280001413" and t>self.circles+2:
            self.circles=t;self.echo=0
        elif k=="2280001804" and 3.5<=t-self.circles<=7 and not self.echo:
            self.echo=t
        if k not in CASTS and k != "2280001425":
            return
        if not t or t < self.last_cast:
            return
        self.last_cast = t
        if k in ("2280001407", "2280001408"):
            self.due = t + (17 if k.endswith("07") else 21)
        if k in ("2280001409", "2280001415", "2280001425"):
            self.due = 0
        self.cue = CASTS.get(k, "")
        self.until = t + 4

    def show(self, t, lead, death, cast=True, predict=True):
        out = self.cue if cast and t < self.until else ""
        left = self.due - t
        if predict and not out and 0 < left <= lead:
            out = "预计算珠  %d 秒   ·   被点离群" % math.ceil(left)
        if death and t < self.down_end:
            out += ("     " if out else "") + self.down
        return out

