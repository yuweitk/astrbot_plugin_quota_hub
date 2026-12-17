"""主动聊天跳过计数、以及多级回退链的判定测试。"""

from __future__ import annotations

from core import quota
from core.models import Quota
from core.quota import ScopeUsage

T0 = 1000.0


# --- 回退链解析 ---------------------------------------------------------


def test_chain_single_provider_wins_over_list():
    q = Quota(10, -1, 5, fallback_provider_id="solo", fallback_providers=("a", "b"))
    assert quota.fallback_chain(q) == ("solo",)


def test_chain_uses_list_when_no_single():
    q = Quota(10, -1, 5, fallback_providers=("a", "b", "a", ""))
    assert quota.fallback_chain(q) == ("a", "b")  # 去重且丢空


def test_chain_empty_by_default():
    assert quota.fallback_chain(Quota()) == ()


# --- 硬上限随级数增长 ---------------------------------------------------


def test_hard_quota_scales_with_chain_length():
    q = Quota(10, -1, 5, fallback_providers=("a", "b"), fallback_call_limit=5)
    assert quota.hard_quota(q).call_limit == 20  # 10 + 2×5


def test_hard_quota_single_tier_unchanged():
    q = Quota(10, -1, 5, fallback_provider_id="p", fallback_call_limit=5)
    assert quota.hard_quota(q).call_limit == 15


# --- 逐级降级 -----------------------------------------------------------


def test_tier_provider_steps_through_chain():
    q = Quota(10, -1, 5, fallback_providers=("a", "b"), fallback_call_limit=3)
    assert quota.tier_provider(q, 9) == ""       # 第 10 次仍在常规额度内
    assert quota.tier_provider(q, 10) == "a"     # 第 11 次进第一级
    assert quota.tier_provider(q, 12) == "a"     # 第 13 次仍第一级
    assert quota.tier_provider(q, 13) == "b"     # 第 14 次进第二级
    assert quota.tier_provider(q, 15) == "b"
    assert quota.tier_provider(q, 16) == ""      # 超出链尾 → 由调用方拦截


def test_tier_provider_token_metric():
    q = Quota(-1, 100, 5, fallback_providers=("a", "b"), fallback_token_limit=50)
    assert quota.tier_provider(q, 0, 90, "tokens") == ""
    assert quota.tier_provider(q, 0, 120, "tokens") == "a"
    assert quota.tier_provider(q, 0, 160, "tokens") == "b"


def test_decide_scopes_walks_chain_then_blocks():
    q = Quota(2, -1, 5, fallback_providers=("a", "b"), fallback_call_limit=2)
    # 常规 2 次；+2×2 硬上限 6。用量 2 → 第 3 次进 a
    d = quota.decide_scopes([ScopeUsage("member", q, 2, 0, T0)], T0 + 1)
    assert d.outcome == "fallback" and d.fallback_provider_id == "a"
    d = quota.decide_scopes([ScopeUsage("member", q, 4, 0, T0)], T0 + 1)
    assert d.outcome == "fallback" and d.fallback_provider_id == "b"
    d = quota.decide_scopes([ScopeUsage("member", q, 6, 0, T0)], T0 + 1)
    assert d.outcome == "block" and d.blocked is True


# --- 主动聊天判定 -------------------------------------------------------


class _Event:
    """最小事件替身：只提供判定主动聊天所需的字段。"""

    def __init__(self, *, wake: bool, private: bool = False, group: str = "g1") -> None:
        self.is_at_or_wake_command = wake
        self._private = private
        self._group = group

    def is_private_chat(self) -> bool:
        return self._private

    def get_group_id(self) -> str:
        return self._group


def _plugin(config: dict | None = None):
    from main import QuotaHub

    plugin = object.__new__(QuotaHub)
    plugin.config = {"charge_proactive": False, **(config or {})}
    return plugin


def test_proactive_when_group_message_not_woken():
    assert _plugin()._is_proactive(_Event(wake=False)) is True


def test_at_bot_is_not_proactive():
    assert _plugin()._is_proactive(_Event(wake=True)) is False


def test_private_chat_is_not_proactive():
    assert _plugin()._is_proactive(_Event(wake=False, private=True)) is False


def test_skip_proactive_follows_config():
    ev = _Event(wake=False)
    assert _plugin()._skip_proactive(ev) is True                    # 默认不计数
    assert _plugin({"charge_proactive": True})._skip_proactive(ev) is False


def test_skip_proactive_never_skips_passive():
    assert _plugin()._skip_proactive(_Event(wake=True)) is False

# --- 主动聊天模型多选 ---------------------------------------------------


def _plugin_with_providers(providers, available):
    """构造只带配置与可用性判定的替身。"""
    from main import QuotaHub

    plugin = object.__new__(QuotaHub)
    plugin.config = {"proactive_provider_ids": providers}
    plugin._fallback_provider_exists = lambda pid: pid in available
    return plugin


def test_proactive_providers_keeps_order_and_dedupes():
    p = _plugin_with_providers(["a", "b", "a", "", None], {"a", "b"})
    assert p._proactive_providers() == ("a", "b")


def test_proactive_provider_picks_first_available():
    p = _plugin_with_providers(["gone", "b", "c"], {"b", "c"})
    assert p._proactive_provider() == "b"


def test_proactive_provider_empty_when_none_available():
    p = _plugin_with_providers(["gone"], set())
    assert p._proactive_provider() == ""


def test_proactive_provider_accepts_legacy_string():
    p = _plugin_with_providers("solo", {"solo"})
    assert p._proactive_providers() == ("solo",)

# --- 引用 AstrBot 回退链 ------------------------------------------------


class _Ctx:
    def __init__(self, conf):
        self._conf = conf

    def get_config(self):
        return self._conf


def _plugin_with_astrbot(conf, skip=1):
    from main import QuotaHub

    plugin = object.__new__(QuotaHub)
    plugin.config = {
        "proactive_provider_source": "astrbot_fallback",
        "proactive_fallback_skip": skip,
    }
    plugin.context = _Ctx(conf)
    return plugin


def _conf(ids):
    return {"agent": {"config": {"model": {"fallback_provider_ids": ids}}}}


def test_reads_astrbot_fallback_chain():
    p = _plugin_with_astrbot(_conf(["a", "b", "c"]))
    assert p._astrbot_fallback_ids() == ("a", "b", "c")


def test_reference_skips_when_configured():
    p = _plugin_with_astrbot(_conf(["main", "b", "c"]), skip=1)
    assert p._proactive_providers() == ("b", "c")


def test_reference_skip_zero_keeps_all():
    p = _plugin_with_astrbot(_conf(["a", "b"]), skip=0)
    assert p._proactive_providers() == ("a", "b")


def test_reference_with_single_entry_and_skip_yields_empty():
    p = _plugin_with_astrbot(_conf(["only"]), skip=1)
    assert p._proactive_providers() == ()


def test_reference_missing_config_is_empty():
    p = _plugin_with_astrbot({})
    assert p._astrbot_fallback_ids() == ()
    assert p._proactive_providers() == ()


def test_reference_dedupes_and_drops_blanks():
    p = _plugin_with_astrbot(_conf(["x", "b", "b", "", None]))
    assert p._astrbot_fallback_ids() == ("x", "b")


def test_manual_source_ignores_astrbot_chain():
    from main import QuotaHub

    plugin = object.__new__(QuotaHub)
    plugin.config = {
        "proactive_provider_source": "manual",
        "proactive_provider_ids": ["mine"],
    }
    plugin.context = _Ctx(_conf(["other"]))
    assert plugin._proactive_providers() == ("mine",)


def test_invalid_source_falls_back_to_manual():
    from main import QuotaHub

    plugin = object.__new__(QuotaHub)
    plugin.config = {"proactive_provider_source": "bogus"}
    assert plugin._proactive_source() == "manual"
