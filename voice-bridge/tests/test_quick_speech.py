import pytest

from app.quick_speech import FixedAnswer, fixed_answer, fixed_lines
from app.llm import ConversationHistory


@pytest.mark.parametrize(("heard", "spoken"), [
    ("你好。", "你好呀，我在听。"),
    ("你叫什么名字？", "我叫喵喵同学。"),
    ("请从易数到5。", "一、二、三、四、五。"),
    ("请从易数到武。", "一、二、三、四、五。"),
    ("请从一，数到五", "一、二、三、四、五。"),
    ("从艺术到武", "一、二、三、四、五。"),
    ("请你从1数到10。", "一、二、三、四、五、六、七、八、九、十。"),
])
def test_closed_forms_only(heard, spoken):
    assert fixed_answer(heard) == spoken
    assert spoken in fixed_lines()
    history = ConversationHistory()
    stream = FixedAnswer(history, spoken).stream_chat(heard)
    stream.defer_history_commit()
    assert list(stream) == [spoken]
    assert not history.snapshot()
    stream.commit_history()
    assert [m["content"] for m in history.snapshot()] == [heard, spoken]
    stream.close()


@pytest.mark.parametrize("text", [
    "从艺术到武术", "艺术到武", "请从一数到五再倒数", "请不要从一数到五",
    "你好，今天天气？", "他说你叫什么名字", "你叫什么名字，用英文回答",
    "重复“你好”", "你是谁的助手", "从易数到命理", "你好，帮我发消息",
    "你好，心率是多少", "你好。谢谢", "从艺术到舞蹈", "从1.5数到5", "嗯", "",
])
def test_leave_other_intents_alone(text):
    assert fixed_answer(text) is None
