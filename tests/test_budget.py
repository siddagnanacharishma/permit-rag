from permit.llm import BudgetedLLM, LLMResult, MockLLM


class Counting:
    def __init__(self):
        self.calls = 0

    def answer(self, question, contexts):
        self.calls += 1
        return LLMResult("real answer")


def test_budget_switches_to_extractive_answers():
    real = Counting()
    llm = BudgetedLLM(real, cap=2, fallback=MockLLM())
    assert llm.answer("q", ["doc text"]).text == "real answer"
    assert not llm.exhausted
    assert llm.answer("q", ["doc text"]).text == "real answer"
    assert llm.exhausted
    out = llm.answer("q", ["doc text"]).text
    assert out.startswith("Based on the documents") and real.calls == 2


def test_budget_resets_on_a_new_day():
    real = Counting()
    llm = BudgetedLLM(real, cap=1, fallback=MockLLM())
    llm.answer("q", ["x"])
    assert llm.exhausted
    llm._day = "1999-01-01"
    assert not llm.exhausted
