"""平台计时原语；不持有轮次、步骤或工具生命周期。"""

from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic_ns, time_ns


def sample_clock() -> dict:
    return {"time": time_ns() // 1_000_000, "monotonic_ns": monotonic_ns()}


@dataclass(slots=True)
class ExecutionTiming:
    start: int | None = None
    first_text: int | None = None
    end: int | None = None

    def begin(self) -> None:
        self.start = monotonic_ns()

    def text(self) -> None:
        if self.first_text is None:
            self.first_text = monotonic_ns()

    def finish(self) -> None:
        self.end = monotonic_ns()

    @contextmanager
    def execution(self):
        self.begin()
        try:
            yield
        finally:
            self.finish()

    def snapshot(self) -> dict | None:
        if self.start is None:
            return None
        result = {"start_ns": self.start}
        if self.first_text is not None:
            result["first_text_ns"] = self.first_text
        if self.end is not None:
            result["end_ns"] = self.end
        return result
