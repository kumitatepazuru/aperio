from collections.abc import Callable
from typing import Any, ClassVar

import aperio_plugin
from aperio import logger
from aperio.item_structures import GeneratorEvent, GeneratorInformation, ItemResult, ItemStructure
from aperio.store import FrameState
from aperio_plugin.event_manager import event
from aperio_plugin.plugin_base.generator_base import (
    GeneratorBuilderReturn,
    VideoEffectGeneratorBase,
    VideoGenerateParameters,
    VideoGeneratorBase,
    VideoObjectGeneratorBase,
)
from lua_runtime import LuaRuntime

from .bridge import LuaBridge
from .constants import LUA_DIR
from .functions.audio import AudioFunctions
from .functions.draw import DrawFunctions, reset_payloads
from .functions.effect import EffectFunctions
from .functions.load import LoadFunctions
from .functions.options import OptionFunctions
from .obj_variables import WRITABLE_VARIABLES, find_root_id, find_timeline_item
from .obj_variables import register as register_obj_variables
from .script_parser import Section, parse_parameters
from .state import ScriptState


class LuaScriptGenerator(VideoGeneratorBase):
    """AviUtl 形式の Lua スクリプトを実行するジェネレーターの共通実装。"""

    extension: ClassVar[str]
    """読み込むスクリプトファイルの拡張子(先頭の.(ドット)を含む)"""
    name_prefix: ClassVar[str] = ""
    """ジェネレーター名のprefix。オブジェクトとエフェクトでファイル名が同じでも、名前が衝突しないようにする"""
    duration_frames: ClassVar[int | None] = None
    """アイテムを追加したときの既定の長さ(フレーム)。None なら呼び出し側に任せる。"""
    starts_with_image: ClassVar[bool]
    """実行を始めた時点で画像を持っているか。エフェクトは前段の画像、カスタムオブジェクトは obj.load するまで持たない"""
    is_aviutl_script: ClassVar[bool] = True
    """obj.getoption("script_name") で、スクリプトのジェネレーターかを見分ける印"""

    @classmethod
    def generator_name(cls, plugin_name: str, section: Section) -> str:
        """このセクションから作られるジェネレーターの名前。"""
        name = f"{plugin_name}.{cls.name_prefix}{section.path.stem}"
        return f"{name}@{section.display_name}" if section.has_header else name

    def __init__(self, name: str, section: Section) -> None:
        super().__init__()
        self.name = name
        self.display_name = section.display_name
        self.description = f"{section.path.name} の Aviutlスクリプト"
        logger.info("successed: " + self.display_name)

        self.location = f"{section.path.name}@{section.display_name}" if section.has_header else section.path.name

        parsed = parse_parameters(section)
        self._runtime = LuaRuntime()
        # スクリプトのパラメータと名前が衝突したら、パラメータ側を警告して捨てる
        register_obj_variables(self._runtime)
        self._bridge = LuaBridge(self._runtime)
        self._register_functions()
        with open(LUA_DIR / "api.lua", encoding="utf-8") as f:
            self._runtime.run(f.read())

        self.parameters = []
        for param in parsed.parameters:
            try:
                self._runtime.add_variable(param.lua_name, param.lua_type, param.default)
            except (ValueError, TypeError) as e:
                logger.warning(f"{self.location}: cannot add variable '{param.lua_name}' to the runtime: {e}")
                continue
            self.parameters.append(param)

        self._prelude = "\n".join(parsed.prelude)
        # Lua のエラーの行番号がファイルの行番号と一致するように、先頭を空行で埋める
        self._script = "\n" * (section.first_line - 1) + "\n".join(section.lines)
        self._last_error: str | None = None
        self._warned: set[str] = set()
        self._state: ScriptState | None = None

    def _register_functions(self) -> None:
        bridge = self._bridge
        bridge.sync_in_handler = lambda values: self.script_state().set_values(values)
        bridge.get_var_handler = self._get_var

        draw = DrawFunctions(self)
        effect = EffectFunctions(self)
        load = LoadFunctions(self)
        options = OptionFunctions(self)
        audio = AudioFunctions(self, lambda values: setattr(bridge, "data", values))
        functions: dict[str, Callable[..., Any]] = {
            "draw": draw.draw,
            "drawpoly": draw.drawpoly,
            "effect": effect.effect,
            "load": load.load,
            "setfont": load.setfont,
            "rand": options.rand,
            "setoption": options.setoption,
            "getoption": options.getoption,
            "getvalue": options.getvalue,
            "getpixel": options.getpixel,
            "getpoint": options.getpoint,
            "getinfo": options.getinfo,
            "getaudio": audio.getaudio,
            "unsupported": options.unsupported,
        }
        for name, func in functions.items():
            bridge.register(name, func)

    # プロパティにしないこと。EventDispatcher はハンドラーを探すために全属性を getattr するので、
    # 実行中以外に例外を投げるプロパティがあるとイベントの配送が失敗する
    def script_state(self) -> ScriptState:
        """いま実行しているスクリプトの状態。"""
        if self._state is None:
            raise RuntimeError("obj.* functions can only be used while the script is running")
        return self._state

    def _get_var(self, name: str) -> float:
        state = self.script_state()
        if name == "w":
            return state.image_size()[0]
        if name == "h":
            return state.image_size()[1]
        return state.values()[name]

    @event(type=GeneratorEvent.New)
    @event(type=GeneratorEvent.RequestStructure)
    def on_request_structure(self, _: dict) -> GeneratorInformation:
        return GeneratorInformation(
            display_name=self.display_name,
            duration_frames=self.duration_frames,
            max_frame=None,
            min_frame=None,
            structure=[param.ui for param in self.parameters],
        )

    def _warn(self, message: str) -> None:
        """警告を出す"""
        message = f"{self.location}: {message}"
        logger.warning(message)

    def warn_once(self, key: str, message: str) -> None:
        if key in self._warned:
            return
        self._warned.add(key)
        self._warn(message)

    def _base_item(self, params: VideoGenerateParameters, timeline_items: list[ItemStructure]) -> ItemStructure.Video | None:
        """
        表示基準座標(obj.x, obj.y)を取るアイテム。params.itemはイベントで加工されている可能性があるので、
        タイムライン上のアイテムを使う。追加アイテムの場合は生成元を遡ったアイテムを使う。
        生成元が見つからない場合は None(処理をskip)。
        """
        item_id = params.item.id
        if params.parent_id is not None:
            root_id = find_root_id(params.parent_id, params.item_results)
            if root_id is None:
                self._warn(f"parent item '{params.parent_id}' of '{item_id}' was not found. Skipping.")
                return None
            item_id = root_id

        item = find_timeline_item(item_id, timeline_items)
        if item is None:
            # 今後 BeforeMakeFrame で id を変えるものが出てきたときのための措置
            self._warn(f"item '{item_id}' was not found in the timeline. Using the item passed to the generator instead.")
            return params.item
        return item

    def _set_variables(self, state: ScriptState, frame_state: FrameState) -> None:
        """スクリプトを実行する前に、Lua 側の変数を設定する。"""
        rt = self._runtime
        params = state.params

        for key, number in state.values().items():
            rt.set_variable(f"obj.{key}", number)
        for axis, b in zip("xyz", state.base_pos):
            rt.set_variable(f"obj.{axis}", b)

        w, h = state.image_size()
        rt.set_variable("obj.w", w)
        rt.set_variable("obj.h", h)
        rt.set_variable("obj.screen_w", frame_state.width)
        rt.set_variable("obj.screen_h", frame_state.height)

        fps = frame_state.fps
        frame = params.frame_number - params.item.start
        total_frame = params.item.end - params.item.start
        rt.set_variable("obj.framerate", fps)
        rt.set_variable("obj.frame", frame)
        rt.set_variable("obj.time", frame / fps if fps > 0 else 0.0)
        rt.set_variable("obj.totalframe", total_frame)
        rt.set_variable("obj.totaltime", total_frame / fps if fps > 0 else 0.0)
        rt.set_variable("obj.layer", params.item.layer + 1)

        args = params.args
        for param in self.parameters:
            value = param.convert(args[param.id]) if param.id in args else param.default
            rt.set_variable(param.lua_name, value)

    def _read_back(self, state: ScriptState) -> None:
        """スクリプトが書き換えた obj.* 変数を state.result に反映する。"""
        values = {name.removeprefix("obj."): float(self._runtime.get_variable(name)) for name in WRITABLE_VARIABLES}
        state.set_values(values)

    def _finish(self, state: ScriptState, succeeded: bool) -> ItemResult | GeneratorBuilderReturn:
        """
        スクリプトの結果を返す。'frm' へ描いていれば(lua_draw.md §4)、または画像が無ければ本体は描かない。
        実行時エラーのときは本体を普段どおり描き、エラーまでに描いた分は残す。
        """
        result = state.result.copy()
        result.additional_items = [*result.additional_items, *state.draws]
        hide = state.empty or (succeeded and state.drawn) or (state.has_image and (result.width == 0 or result.height == 0))
        if hide:
            # TODO: 原作は本体の描画と同時に後ろのエフェクトも打ち切るが、マネージャーに後回しフラグが無いので
            #       透明にして隠すだけ。後ろのエフェクトはこの(透明な)本体に対して走る
            result.alpha = 0.0
        if state.builder.get_id_tree():
            return GeneratorBuilderReturn(state.builder, result)
        return result

    def generate(self, params: VideoGenerateParameters) -> ItemResult | GeneratorBuilderReturn:
        store_state = aperio_plugin.context.store_manager.get_state()
        base = self._base_item(params, store_state.timeline_items)
        if base is None:
            return params.item_result

        reset_payloads(params.structure_id)
        state = ScriptState(params=params, base=base, result=params.item_result.copy(), has_image=self.starts_with_image)
        self._state = state
        succeeded = False
        try:
            self._set_variables(state, store_state.frame_state)
            if self._prelude:
                self._runtime.run(self._prelude)
            self._runtime.run(self._script)
            self._read_back(state)
            succeeded = True
        except Exception as e:
            # 毎フレーム同じエラーを出さないよう、内容が変わったときだけ出す
            message = f"{self.location}: {e}"
            if message != self._last_error:
                logger.error(message)
                self._last_error = message
        finally:
            self._state = None

        if succeeded:
            self._last_error = None
        return self._finish(state, succeeded)


class LuaScriptEffect(LuaScriptGenerator, VideoEffectGeneratorBase):
    """AviUtl のアニメーション効果スクリプト(.anm)を実行するエフェクト。"""

    extension = ".anm"
    starts_with_image = True


class LuaScriptObject(LuaScriptGenerator, VideoObjectGeneratorBase):
    """AviUtl のオブジェクトスクリプト(.obj)を実行するオブジェクト。"""

    extension = ".obj"
    name_prefix = "obj."
    duration_frames = 300
    starts_with_image = False
