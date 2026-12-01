"""Lua と Python の橋渡し。

lua_runtime の関数は引数の数が固定・スカラーのみ・戻り値1つで、コールバック中にランタイムの変数を読み書きできない。
そこで Lua 側のラッパー(lua/api.lua)が次の手順で呼ぶ:

1. ``__aviutl.begin(name)`` → 引数を1つずつ ``__aviutl.arg_*`` で積む → ``__aviutl.finish()`` で関数を実行し、戻り値の個数を受け取る
2. 戻り値は ``__aviutl.ret_type(i)`` と ``__aviutl.ret_num/str/bool(i)`` で1つずつ取り出す
3. テーブルで返す大量の数値(getaudio)は ``__aviutl.data_count()`` / ``__aviutl.data(i)`` で取り出す
4. obj.ox〜obj.aspect は ``__aviutl.sync_in(...)`` で Python に渡し、``__aviutl.get_var(name)`` で受け取る
"""

from collections.abc import Callable, Sequence
from typing import Any

from lua_runtime import LuaRuntime

from .transform import VALUE_KEYS

type LuaArg = float | str | bool | None
type Function = Callable[..., Any]

_TABLE_MARKER = object()
"""テーブルなどスカラー以外の引数。中身は渡せないので印だけ置く。"""


class LuaBridge:
    def __init__(self, runtime: LuaRuntime) -> None:
        self._functions: dict[str, Function] = {}
        self._name = ""
        self._args: list[Any] = []
        self._results: list[Any] = []
        self.data: Sequence[float] = ()
        """``__aviutl.data(i)`` で Lua に渡す数値列"""
        self.sync_in_handler: Callable[[dict[str, float]], None] = lambda _: None
        self.get_var_handler: Callable[[str], float] = lambda _: 0.0

        rt = runtime
        rt.add_function("__aviutl.begin", self._begin, None, str)
        rt.add_function("__aviutl.arg_num", self._args.append, None, float)
        rt.add_function("__aviutl.arg_str", self._args.append, None, str)
        rt.add_function("__aviutl.arg_bool", self._args.append, None, bool)
        rt.add_function("__aviutl.arg_nil", lambda: self._args.append(None), None)
        rt.add_function("__aviutl.arg_other", lambda _: self._args.append(_TABLE_MARKER), None, str)
        rt.add_function("__aviutl.finish", self._finish, int)
        rt.add_function("__aviutl.ret_type", self._ret_type, str, int)
        rt.add_function("__aviutl.ret_num", lambda i: float(self._results[i - 1]), float, int)
        rt.add_function("__aviutl.ret_str", lambda i: str(self._results[i - 1]), str, int)
        rt.add_function("__aviutl.ret_bool", lambda i: bool(self._results[i - 1]), bool, int)
        rt.add_function("__aviutl.data_count", lambda: len(self.data), int)
        rt.add_function("__aviutl.data", lambda i: float(self.data[i - 1]), float, int)
        rt.add_function("__aviutl.sync_in", self._sync_in, None, *([float] * len(VALUE_KEYS)))
        rt.add_function("__aviutl.get_var", lambda name: float(self.get_var_handler(name)), float, str)

    def register(self, name: str, func: Function) -> None:
        """Lua から ``call(name, ...)`` で呼べる関数を登録する。func は戻り値を1つ、tuple で複数、None で0個返す。"""
        self._functions[name] = func

    def _begin(self, name: str) -> None:
        if name not in self._functions:
            raise ValueError(f"unknown function '{name}'")
        self._name = name
        self._args.clear()

    def _finish(self) -> int:
        args = [None if a is _TABLE_MARKER else a for a in self._args]
        self._args.clear()
        result = self._functions[self._name](*args)
        if result is None:
            self._results = []
        elif isinstance(result, tuple):
            self._results = list(result)
        else:
            self._results = [result]
        return len(self._results)

    def _ret_type(self, i: int) -> str:
        value = self._results[i - 1]
        if value is None:
            return "nil"
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, (int, float)):
            return "number"
        return "string"

    def _sync_in(self, *values: float) -> None:
        self.sync_in_handler(dict(zip(VALUE_KEYS, values)))
