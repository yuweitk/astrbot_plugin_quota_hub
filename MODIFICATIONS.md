# 改动说明 / Modifications

本仓库是 **astrbot_plugin_quota_hub（配额中枢）** 的修改版本，基于原作者
**Dracowyn** 的 MIT 许可开源项目。

- 原作者 / Original author：**Dracowyn**
- 原项目 / Upstream：https://github.com/Dracowyn/astrbot_plugin_quota_hub
- 原版权 / Copyright (c) 2026 Dracowyn，完整许可见 [LICENSE](LICENSE)
- 本修改版维护者 / Modified by：**雨爲（yuweitk）**
- 基线版本 / Base version：**v0.4.1**
- 本修改版版本 / This version：**v0.4.2**

依据 MIT License，本仓库保留原作者的完整版权声明与许可文本；下列改动部分
由本仓库维护者完成，同样以 MIT License 发布。

---

## 一、改动范围总览

只修改了 4 个源文件、1 个元数据文件、1 个更新日志，并新增 1 个测试文件。
其余文件与原版 v0.4.1 完全一致。

| 文件 | 新增行 | 删除行 | 说明 |
|---|---:|---:|---|
| `main.py` | +73 | -6 | 主动聊天判定、回退链读取与逐级校验 |
| `core/quota.py` | +63 | -5 | 回退链解析、分级供应商、硬上限随级数增长 |
| `core/models.py` | +3 | -0 | `Quota` 新增 `fallback_providers` 字段 |
| `_conf_schema.json` | +25 | -1 | 3 个新配置项，均为模型选择器 |
| `metadata.yaml` | +1 | -1 | 版本号 0.4.1 → 0.4.2 |
| `CHANGELOG.md` | +21 | -0 | 记录本次改动 |
| `tests/test_proactive_chain.py` | 新增 | — | 13 项测试 |

---

## 二、新增功能（本修改版原创）

### 1. 主动聊天不计入配额

**配置项**：`charge_proactive`（`bool`，默认 `false`）

**行为**：主动聊天指机器人在群聊中未被 @ / 唤醒、按概率自行插话的回复。
默认情况下这类回复**既不计数也不拦截**，避免机器人自行插话把群额度耗尽。
开启后与被动回复同等计数。

**判定依据**：AstrBot 的 `is_at_or_wake_command` 标记。该标记由唤醒检查阶段
（`astrbot/core/pipeline/waking_check/stage.py`）统一写入：显式 @、唤醒前缀、
引用机器人消息、私聊都会置真。因此「群聊 + 该标记为假」即为主动插话。

**代码位置**：
- `main.py` → `QuotaHub._is_proactive()`
- `main.py` → `QuotaHub._charge_proactive()`
- `main.py` → `QuotaHub._skip_proactive()`
- `main.py` → `QuotaHub._enforce()` 开头处提前返回（不写 `_quota_hub_eid`，
  因此 `on_llm_response` 也不会累加 Token）

### 2. 主动聊天专用模型

**配置项**：`proactive_provider_ids`（`list[string]`，默认空）

**界面**：`_special: "select_providers"`，与 AstrBot 的「回退对话模型」同一控件，
可多选并拖动排序。

**行为**：主动插话时按配置顺序取第一个当前可用的模型（已加载且支持对话）；
全部不可用或留空则沿用当前默认模型。由于主动聊天默认不计数，用它可以让插话走
便宜的模型，避免消耗主模型额度。

**引用 AstrBot 回退链**：配置项 `proactive_provider_source`（`manual` /
`astrbot_fallback`）与 `proactive_fallback_skip`（默认 0）。选「引用」时插件在运行时
读取 AstrBot 全局配置 `agent.config.model.fallback_provider_ids`，按顺序取用。
这样两处不必重复维护同一份模型列表。

之所以用运行时读取而非配置界面直选：AstrBot 的配置控件 `select_providers` 只能
点选具体模型，无法表达「引用另一个配置项的第 N 项到末尾」这种相对引用。

**已知限制**：AstrBot 的模型回退链由全局配置 `fallback_provider_ids` 决定
（`main_agent/builder.py` 中 `resolve_fallback_providers` 读取 `config`，
不读 `event` extra），插件无法按单次请求覆盖。因此本项只决定「用哪个模型」，
模型请求失败后的逐级重试仍由 AstrBot 自身机制接管。

**代码位置**：
- `main.py` → `QuotaHub._astrbot_fallback_ids()`：读取 AstrBot 全局回退链
- `main.py` → `QuotaHub._proactive_source()`：解析来源选项
- `main.py` → `QuotaHub._proactive_providers()`：按顺序去重 / 引用全局链
- `main.py` → `QuotaHub._proactive_provider()`：取第一个可用模型
- `main.py` → `QuotaHub._preselect_fallback()` 中对主动聊天的分支

### 3. 多级回退模型链

**配置项**：`fallback_providers`（`list[string]`，默认空）

**行为**：按顺序逐级降级。超出常规上限后先用第 1 个模型，其额度用完再用第 2 个，
依次降级，链尾用尽才拦截。每级各消耗一份 `fallback_call_limit`。
硬上限 = 常规上限 + 级数 × 每级回退额度。

单个 `fallback_provider_id` 非空时仍以它为准，保持原版行为不变。

**界面**：使用 AstrBot 原生配置控件 `_special: "select_providers"`（多选 + 排序），
与原版配置里的「回退对话模型」是同一个控件；`fallback_provider_id` 与
`proactive_provider_id` 使用 `_special: "select_provider"`（单选下拉）。
因此无需自绘界面，配置体验与 AstrBot 原生一致。

**代码位置**：
- `core/quota.py` → `fallback_chain()`：解析生效的供应商顺序
- `core/quota.py` → `tier_provider()`：按已用量决定当前应使用的级别
- `core/quota.py` → `hard_quota()`：硬上限随级数增长
- `core/quota.py` → `_short_decision()`：改用分级供应商
- `core/models.py` → `Quota.fallback_providers` 字段
- `main.py` → `QuotaHub._fallback_providers()`
- `main.py` → `QuotaHub._scope_items()`：逐级校验供应商有效性

---

## 三、原版已有功能（非本次改动）

以下能力由原作者 **Dracowyn** 实现，本修改版未改动其逻辑：

- 作用域体系（私聊个人 / 群共享池 / 群内成员）与四层覆盖链
- 短窗口（滑动）与长窗口（锚定）判定
- 自助重置、自动重置、重置次数发放与申请审批
- 拦截提示、回退提示的模板与冷却
- Token 统计、用量历史、中台面板
- 数据存储、清理与归档

---

## 四、如何只取原版

若只想使用原作者版本，请直接从上游获取：
https://github.com/Dracowyn/astrbot_plugin_quota_hub

本仓库的所有改动都列在上方，可逐条对照 `git diff` 复核。
