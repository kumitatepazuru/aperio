"""rand / setoption / getoption / getvalue / getpixel / getpoint / getinfo(lua_options.md)。"""

import math
import os
import zlib
from typing import Any

import aperio_plugin
from aperio.item_structures import ItemStructure

from ..constants import SCRIPTS_DIR
from ..obj_variables import find_layer_item, zoom_aspect
from . import Host

BLEND_MODES = (
    "normal",
    "add",
    "subtract",
    "multiply",
    "screen",
    "overlay",
    "lighten",
    "darken",
    "luminance",
    "chroma",
    "linear_burn",
    "linear_light",
    "difference",
)
"""setoption("blend", n) の n → ブレンドモードの id(base の基本合成モードの id)"""

_MASK64 = (1 << 64) - 1


def _mix64(x: int) -> int:
    """splitmix64 の混ぜる部分。"""
    x = (x + 0x9E3779B97F4A7C15) & _MASK64
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & _MASK64
    return x ^ (x >> 31)


class OptionFunctions:
    def __init__(self, host: Host) -> None:
        self.host = host

    # --- 共通 ---

    def _relative_frame(self) -> int:
        params = self.host.script_state().params
        return params.frame_number - params.item.start

    def _object_time(self, item: ItemStructure.Video) -> float:
        fps = aperio_plugin.context.store_manager.get_state().frame_state.fps
        return (self.host.script_state().params.frame_number - item.start) / fps if fps > 0 else 0.0

    def _track(self, index: int) -> float | None:
        """UI で設定された trackN の現在値。"""
        args = self.host.script_state().params.args
        for p in self.host.parameters:
            if p.id == f"track{index}":
                return float(p.convert(args[p.id]) if p.id in args else p.default)
        return None

    def unsupported(self, name: Any) -> None:
        self.host.warn_once(f"unsupported:{name}", f"{name} is not supported yet.")

    # --- rand ---

    def rand(self, st: Any = None, ed: Any = None, seed: Any = None, frame: Any = None) -> int:
        """
        同じオブジェクト・同じフレームなら常に同じ値になる乱数。
        seed が省略・正ならオブジェクトごとに異なり、負なら全オブジェクトで同じになる。
        """
        # TODO: 原作の乱数のアルゴリズムは未解析なので、値は AviUtl とは一致しない
        if st is None or ed is None:
            raise ValueError("rand: st_num and ed_num are required")
        lo, hi = sorted((math.floor(float(st)), math.floor(float(ed))))
        frame_value = self._relative_frame() if frame is None else math.floor(float(frame))
        seed_value = 0 if seed is None else math.floor(float(seed))
        object_key = 0 if seed_value < 0 else zlib.crc32(self.host.script_state().params.item.id.encode())
        h = _mix64(_mix64(_mix64(seed_value & _MASK64) ^ object_key) ^ (frame_value & _MASK64))
        return lo + h % (hi - lo + 1)

    # --- setoption ---

    def setoption(self, name: Any = None, value: Any = None, option: Any = None) -> None:
        state = self.host.script_state()
        key = str(name).lower()
        match key:
            case "blend":
                if not isinstance(value, (int, float)):
                    # 名前指定(alpha_add など)は tempbuffer 専用で、'frm' では描画フィルタの値で上書きされる(lua_options.md §6)
                    return
                mode = min(max(math.floor(value), 0), 15)
                if mode >= len(BLEND_MODES):
                    self.host.warn_once(f"blend:{mode}", f'setoption("blend", {mode}) is not a known blend mode. Using normal.')
                    mode = 0
                # 数値指定は描画フィルタ(アイテム自身)の合成モードが通常のときだけ効き、"force" なら常に効く
                if option == "force" or state.base.blend_mode == BLEND_MODES[0]:
                    state.result.blend_mode = BLEND_MODES[mode]
            case "draw_state":
                state.drawn = bool(value) if not isinstance(value, (int, float)) or isinstance(value, bool) else value != 0
            case "drawtarget" | "dst":
                target = str(value).lower()
                if target in ("tempbuffer", "tmp"):
                    # TODO: tempbuffer は自動破棄されないヒープテクスチャが無いので未実装
                    self.host.warn_once("drawtarget", 'setoption("drawtarget", "tempbuffer") is not supported yet.')
            case "culling":
                # TODO: 裏面を描かない。受け手の命令が未確認(lua_options.md §5)で、3D 用の実装と思われるので今は何もしない
                pass
            case "billboard" | "shadow":
                # TODO: カメラ制御の外では効かない(lua_options.md §2, §3)。カメラ制御が無いので何もしない
                pass
            case "antialias":
                # TODO: ポリゴンの辺のアンチエイリアス(lua_options.md §1)。合成に辺のアンチエイリアスの指定が無いので何もしない
                pass
            case "focus_mode":
                # TODO: フォーカス枠は UI の機能なので今は実装しない
                pass
            case "camera_param":
                # カメラ制御の外では何も読まずに戻る(lua_options.md §7.2)。カメラ制御が無いので常にこれ
                pass
            case _:
                self.host.warn_once(f"setoption:{key}", f'setoption("{name}") is not supported.')

    # --- getoption ---

    def getoption(self, name: Any = None, value: Any = None, skip: Any = None) -> Any:
        match str(name).lower():
            case "track_mode":
                # TODO: キーフレームが無いので常に「移動無し」
                return 0
            case "section_num":
                # TODO: キーフレームが無いので常に区間は1つ
                return 1
            case "script_name":
                return self._script_name(0 if value is None else math.floor(float(value)))
            case "gui":
                # TODO: 動画の出力中かどうかが store に無いので常に表示
                return True
            case "camera_mode":
                # TODO: カメラ制御が無いので常にカメラ制御対象外
                return 0
            case "multi_object":
                # TODO: 個別オブジェクトの機能が無いので常に無効
                return False
        return None

    def _script_name(self, offset: int) -> str:
        # TODO: skip(無効なフィルタ効果を飛ばす)は、フィルタ効果の有効/無効が無いので無視している
        params = self.host.script_state().params
        structures = [params.item.object, *params.item.effects]
        ids = [s["id"] for s in structures]
        if params.structure_id not in ids:
            return ""
        index = ids.index(params.structure_id) + offset
        if not 0 <= index < len(structures):
            return ""
        generator = aperio_plugin.plugin_manager.generators.find(structures[index]["name"])
        if generator is None or not getattr(generator, "is_aviutl_script", False):
            return ""
        return generator.display_name

    # --- getvalue ---

    def getvalue(self, target: Any = None, time: Any = None, section: Any = None) -> Any:
        # TODO: キーフレームが無いので値は時間によらず一定。time / section は無視している
        state = self.host.script_state()
        if isinstance(target, (int, float)) and not isinstance(target, bool):
            return self._track(math.floor(target))
        name = str(target)
        item: ItemStructure.Video | None = state.base
        if name.startswith("layer") and "." in name:
            layer_text, _, name = name[len("layer") :].partition(".")
            if not layer_text.isdigit():
                return None
            timeline = aperio_plugin.context.store_manager.get_state().timeline_items
            item = find_layer_item(timeline, int(layer_text) - 1, state.params.frame_number)
        if item is None:
            return None
        zoom, aspect = zoom_aspect(item.scale[0] / 100.0, item.scale[1] / 100.0)
        match name:
            case "x":
                return item.x
            case "y":
                return item.y
            case "z" | "rx" | "ry":
                # ItemStructure に Z 座標・X/Y 軸回転は無い
                return 0.0
            case "rz":
                return item.rotation
            case "zoom":
                return zoom * 100.0
            case "aspect":
                return aspect
            case "alpha":
                return item.alpha / 100.0
            case "time":
                return self._object_time(item)
            case "scenechange":
                # TODO: シーンチェンジは今は実装しない
                return None
        return None

    # --- getpixel / getpoint / getinfo ---

    def getpixel(self) -> tuple[int, int]:
        return self.host.script_state().pixel_size()

    def getpoint(self, target: Any = None, option: Any = None) -> Any:
        # TODO: キーフレームが無いので、常にキーフレームが入っていない(移動無し)ときの値を返す
        state = self.host.script_state()
        params = state.params
        if isinstance(target, (int, float)) and not isinstance(target, bool):
            if math.floor(target) not in (0, 1):
                return None
            return self._track(0 if option is None else math.floor(float(option)))
        match str(target):
            case "num":
                return 2
            case "index":
                total = params.item.end - params.item.start
                return self._relative_frame() / total if total > 0 else 0.0
            case "time":
                return self._object_time(params.item)
            case "accelerate" | "decelerate":
                return False
            case "param":
                return 0
            case "link":
                return 0, 1
        return None

    def getinfo(self, name: Any = None, *_: Any) -> Any:
        match str(name):
            case "script_path":
                return str(SCRIPTS_DIR) + os.sep
            case "saving":
                # TODO: 動画の出力中かどうかが store に無いので常に非出力中
                return False
            case "image_max":
                size = aperio_plugin.context.image_generator.maximum_texture_size
                return size, size
        return None
