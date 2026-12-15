"""思考摘要走预览，不写进已提交回复。"""

import asyncio
from pathlib import Path
import tempfile

from tests.tui_support import interface, reached, send


def test_ac_ui_162():
    ready = asyncio.Event()

    async def model(request):
        yield {"kind": "thinking", "text": "先看目录"}
        yield {"kind": "thinking", "text": "先看目录，再改"}
        await ready.wait()
        yield "正文"

    async def case():
        with tempfile.TemporaryDirectory() as raw:
            async with interface(Path(raw), model) as (app, pipe, controller):
                await send(app, "看一下再改")
                await reached(lambda: any(
                    frame.get("channel") == "thinking" and frame.get("text") == "先看目录，再改"
                    for frame in controller.state.previews.values()
                ))
                assert "思考 先看目录，再改" in app.panel_text(80, 16).plain
                assert "正文" not in app.panel_text(80, 16).plain
                ready.set()
                await reached(lambda: controller.state.turn_state == "succeeded")
                answers = [event.get("text") for event in controller.state.events if event.get("kind") == "assistant"]
                assert answers == ["正文"]

    asyncio.run(case())
