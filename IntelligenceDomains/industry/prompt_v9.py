"""v9 复用 v8 的登记目录和协议描述，按证据区分状态并压缩重复表述。"""
from .prompt_v8 import build_industry_prompt_v8
from .schema import DEFAULT_EVENT_REGISTRY


def build_industry_prompt_v9(registry=DEFAULT_EVENT_REGISTRY) -> str:
    text = build_industry_prompt_v8(registry)
    edits = (
        ("# 无价值：", """先核对谁说、谁做、到哪一步。企业指引、记者转述和机构预测分别归因；预测份额不能写成企业目标，目标不能写成实绩。只有市场预测或政策倡议且无上述新增事实时判低。若同文另有实际投入或经营变化，独立判断，不能随预测一起丢弃。
综述或对比报道：先逐一找出各主体的独立经营变化，不能只选最显眼的一家。摘要写行业总量或主要对比；EVENT_TEXT逐一交代重要主体、不同阶段和关键数字，超过事件槽位也保留。若有两至三项独立重大行动，events分别提取，反复报道同一事实才合并。
报道日期不等于行动时间。保留关键限定词和可核实的来源，标题、评级与结构化事件的阶段一致。

# 无价值："""),
        ("去重事实简报，通常1–3句；容纳关键对象、前后值、时间、来源与限制，最多1600字符。",
         "独立可读的事实简报，单一行动通常60–140字。多主体综述不设短句预算，必要时扩至500字。保留主体、动作、来源、时间、关键数值和限制。勿照抄摘要或加入评级。理由写增量，影响写直接后果，提示只写验证点，三者不复述简报。"),
        ("独立重要行动可分开；", "同一行动的披露、数字和预期后果不拆事件；仅独立重要行动另列，勿遗漏不同主体的实质行动；"),
        ("拟议用intention=planned或phase=planned。",
         "逐项核对该谓词的L组，只有组内明确列出相应键值才写intention=planned或phase=planned；无合法阶段时在标题和简报保留拟议语气，不自行造值。"),
        ('例如{"normalized":"2026-10","surface":"2026年10月"}',
         '例如"time":{"event_time":{"normalized":"2026-10","surface":"2026年10月"}}'),
        ("金额、数量、比例及原文surface", "关键金额、数量、比例及连续原文surface"),
        ("均非ratio。", "均非ratio。由20%升至25%是增加5个百分点，不能写成增长5%。金额前后值用number及明确币种单位，currency只给money。区间缺单值时保留原文范围，勿编造中点。"),
        ("只交付一个顶层JSON对象。", "检查每个predicate.surface均逐字可查，不能用目录标签改写原文；每个角色有证据。只交付一个顶层JSON对象。"),
    )
    for before, after in edits:
        if text.count(before) != 1:
            raise ValueError(f"industry v9 基线段落不唯一 {before!r}")
        text = text.replace(before, after)
    return text + """
# 最终覆盖检查
以全文主题选主事件，禁止将综述缩成个案。若正文用多个企业对比行业变化，先写全局结论与统计口径，再列各家差别。例：甲扩产、乙关厂、丙出售业务，EVENT_BRIEF应概括三方分化，EVENT_TEXT必须覆盖甲乙丙及其动作，events分别写三项。此时不套用单公司示例和单句字数目标。若仅一家有实质行动，其余只是背景，则只抽一家。勿复制示例。
逐个检查qualifiers的type和value成对合法。禁止phase=pending；仅正文明确等待授权且该组允许时可用authorization=pending。已申请、待审查不等于已获批或已完成，无准确枚举时保留文字阶段并省略该限定项。不得凭本篇出现就断言首次。
"""
