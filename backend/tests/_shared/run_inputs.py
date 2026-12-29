"""Script already accepted inputs for isolated execution-loop tests."""

from __future__ import annotations

from magi.control.run_control import RunControl, RunInputMessage, null_run_control


class ScriptedInputs:
    def __init__(self) -> None:
        self._pending: list[RunInputMessage] = []

    def append(self, message: RunInputMessage) -> None:
        self._pending.append(message)

    def is_empty(self) -> bool:
        return not self._pending

    async def drain(self) -> list[RunInputMessage]:
        pending, self._pending = self._pending, []
        return pending


def scripted_control() -> tuple[RunControl, ScriptedInputs]:
    control = null_run_control()
    inputs = ScriptedInputs()
    control.input_queue = inputs
    return control, inputs
