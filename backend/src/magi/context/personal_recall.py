"""Stable bilingual guidance for turns that can query personal history."""


def personal_recall_guidance(*, cjk: bool) -> str:
    return (
        (
            "# 本轮先决定是否查记录\n"
            "若用户在追问自己过去的经历、接触的内容或说过的话，即使是在闲聊或要找某个模糊细节，"
            "第一步也先调用 memory_query，用 query 传完整原话。除用户指定的范围外不要添加筛选条件。"
            "背景摘要和角色示例不是查证结果。等记录返回后再按角色口吻回应。一般知识、普通闲聊、用户拒绝时不查。"
            "本轮已查过就直接使用结果。回忆具体事实时用提问的语言简短作答，保留原名、单位和条件。"
            "不要补充个人经历、猜测原因、常识建议或闲聊。事实不明时直接说明，最多追问一个必要线索。"
        )
        if cjk
        else (
            "# Recall this turn\n"
            "For personal history, even a casual question, check memory_query before replying in character. "
            "Use the original question and only explicit restrictions. Background and style examples cannot "
            "verify personal details. Skip general chat, general knowledge and opted-out requests. "
            "Use an existing result from this turn. Answer factual recall briefly in the language of the "
            "question, preserving names, units and conditions. Avoid advice, anecdotes or speculative explanations."
        )
    )
