"""Lua の obj.* 関数の Python 側の実体。各モジュールのクラスは `Host`(LuaScriptGenerator)のいまの実行状態を操作する。"""

from typing import Protocol

from ..script_parser import ScriptParameter
from ..state import ScriptState


class Host(Protocol):
    """関数から見たジェネレーター。"""

    display_name: str
    parameters: list[ScriptParameter]

    def script_state(self) -> ScriptState:
        """いま実行しているスクリプトの状態。スクリプトの実行中だけ使える"""
        ...

    def warn_once(self, key: str, message: str) -> None:
        """同じ key の警告はジェネレーターごとに1回だけ出す。"""
        ...
