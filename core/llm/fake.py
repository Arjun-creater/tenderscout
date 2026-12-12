"""FakeLLM: scripted answers for tests. No network, no key, deterministic.

Script answers per prompt *name* (not version, so bumping a prompt version
doesn't break unrelated tests). An answer is either a fixed model instance or
a function of the rendered variables, which lets a test answer differently
per call (e.g. per candidate project) or raise LLMRefusalError.

Every call is recorded in `.calls`, so tests can assert on what was actually
sent, e.g. that extraction got retrieved chunks and not the whole tender.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from pydantic import BaseModel

from core.llm.client import LLMError, LLMResult, PromptSpec, Usage

Responder = BaseModel | Callable[[Mapping[str, str]], BaseModel]


@dataclass(frozen=True)
class FakeCall:
    prompt: PromptSpec
    variables: Mapping[str, str]
    user: str  # the rendered user message

    @property
    def approx_input_tokens(self) -> int:
        return (len(self.prompt.system) + len(self.user)) // 4


class FakeLLM:
    model_name = "fake-llm"

    def __init__(self, responses: Mapping[str, Responder] | None = None) -> None:
        self.responses: dict[str, Responder] = dict(responses or {})
        self.calls: list[FakeCall] = []

    def ensure_ready(self) -> None:
        pass  # always ready: no network, no key

    def calls_for(self, prompt_name: str) -> list[FakeCall]:
        return [c for c in self.calls if c.prompt.name == prompt_name]

    async def structured[T: BaseModel](
        self, prompt: PromptSpec, variables: Mapping[str, str], schema: type[T]
    ) -> LLMResult[T]:
        call = FakeCall(prompt=prompt, variables=dict(variables), user=prompt.render(variables))
        self.calls.append(call)
        try:
            responder = self.responses[prompt.name]
        except KeyError:
            raise LLMError(f"FakeLLM has no scripted answer for prompt {prompt.name!r}") from None
        answer = responder(call.variables) if callable(responder) else responder
        if not isinstance(answer, schema):
            raise LLMError(
                f"FakeLLM answer for {prompt.name!r} is {type(answer).__name__}, "
                f"expected {schema.__name__}"
            )
        usage = Usage(
            model=self.model_name,
            prompt=prompt.ref,
            input_tokens=call.approx_input_tokens,
            output_tokens=len(answer.model_dump_json()) // 4,
            cost_usd=Decimal(0),
        )
        return LLMResult(output=answer, usage=usage)
