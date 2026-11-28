from __future__ import annotations

from ecp_tools.agent import AgentErrorCode


class AgentCommandError(RuntimeError):
    def __init__(self, code: AgentErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
