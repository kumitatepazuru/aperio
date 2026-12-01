"""obj.load / obj.setfont(tempbuffer_vs_framebuffer.md §1/§5、lua_load_layer_before.md)。

読み込みは種別に関係なく、画像を差し替えたうえで obj.ox〜obj.aspect を素(描画フィルタ = アイテム自身の値だけ)に戻す。
"""

import math
import os
from typing import Any

import aperio_plugin
from aperio import gpu_util
from aperio.avloader import PyImageLoader, PyVideoLoader
from aperio.gpu_util import PyCompiledTextureFunc
from aperio.item_structures import ItemResult, ItemStructure
from aperio.text_rendering import PyTextSpec
from aperio_plugin.generator_registry import GeneratorNotFoundError
from aperio_plugin.plugin_base.generator_base import GeneratorKind

from ..obj_variables import find_layer_item
from ..state import ScriptState
from . import Host
from .effect import run_generator

LOAD_TYPES = ("movie", "image", "text", "figure", "framebuffer", "tempbuffer", "layer", "before")

FIGURE_GENERATOR = "base_object.figure_object"
FIGURE_SHAPES = {
    "背景": "background",
    "円": "circle",
    "四角形": "rectangle",
    "三角形": "triangle",
    "五角形": "pentagon",
    "六角形": "hexagon",
    "星型": "star",
}
"""AviUtl の図形名 → 図形オブジェクトの shape。これ以外は figure フォルダの PNG の名前として渡す"""


def color_to_rgba(col: int, alpha: float = 1.0) -> tuple[float, float, float, float]:
    col = int(col) & 0xFFFFFF
    return ((col >> 16 & 0xFF) / 255, (col >> 8 & 0xFF) / 255, (col & 0xFF) / 255, alpha)


class LoadFunctions:
    def __init__(self, host: Host) -> None:
        self.host = host
        image_generator = aperio_plugin.context.image_generator
        self._image_generator = image_generator
        self._videos: dict[str, tuple[PyVideoLoader, PyCompiledTextureFunc]] = {}
        self._images: dict[str, tuple[PyImageLoader, PyCompiledTextureFunc]] = {}
        self._text_func = PyCompiledTextureFunc("aviutl_lua_text", aperio_plugin.context.text_renderer.render_text_for_pipeline)

    # --- 共通 ---

    def _reset_result(self, state: ScriptState, width: int, height: int) -> ItemResult:
        """素の変形(アイテム自身の値だけ)で大きさ width×height の結果。追加アイテムとブレンドモードは引き継ぐ。"""
        result = ItemResult.from_item(state.base, width, height)
        result.additional_items = state.result.additional_items
        result.blend_mode = state.result.blend_mode
        return result

    def _set_texture(self, state: ScriptState, func: PyCompiledTextureFunc, params: Any, width: int, height: int) -> None:
        # 読み込まれていた画像は捨てる(入力無しで実行する)
        state.builder = state.builder.add_texture_func(func, params, width, height, no_inputs=True)
        state.result = self._reset_result(state, width, height)
        state.has_image = True
        state.empty = False

    def _set_empty(self, state: ScriptState) -> None:
        """0×0 の画像にする(最後に本体を描かない)。"""
        state.result = self._reset_result(state, state.result.width, state.result.height)
        state.empty = True

    # --- obj.load ---

    def load(self, kind: Any = None, *args: Any) -> Any:
        state = self.host.script_state()
        if kind not in LOAD_TYPES:
            # TODO: 種別を省略したときの推定(0x1005f810)は未解析なので未対応
            self.host.warn_once("load:auto", "obj.load without a type is not supported yet. Specify the type explicitly.")
            return None
        match kind:
            case "movie":
                return self._movie(state, *args)
            case "image":
                self._image(state, *args)
            case "text":
                self._text(state, *args)
            case "figure":
                self._figure(state, *args)
            case "layer":
                self._layer(state, *args)
            case _:
                # TODO: framebuffer / tempbuffer は自動破棄されないヒープテクスチャが無いので、
                #       before は直前オブジェクトをマネージャーから取れないので未実装
                self.host.warn_once(f"load:{kind}", f'obj.load("{kind}") is not supported yet.')
        return None

    def _movie(self, state: ScriptState, file: Any = None, time: Any = None, flag: Any = None) -> float | None:
        path = str(file or "")
        entry = self._videos.get(path)
        if entry is None:
            if not os.path.isfile(path):
                self.host.warn_once(f"movie:{path}", f"obj.load: movie file '{path}' was not found.")
                return None
            loader = PyVideoLoader(path=path, image_generator=self._image_generator)
            entry = (loader, PyCompiledTextureFunc("aviutl_lua_movie", loader.get_frame_for_pipeline))
            self._videos[path] = entry
        loader, func = entry
        fps = aperio_plugin.context.store_manager.get_state().frame_state.fps
        params = state.params
        seconds = (params.frame_number - params.item.start) / fps if time is None else float(time)
        # TODO: flag(アルファの有無)は反映していない
        # 動画オブジェクトと同じく、フレーム番号は1始まりでプロジェクトの fps 基準
        self._set_texture(state, func, (max(0, math.floor(seconds * fps)) + 1, fps), loader.width, loader.height)
        return loader.frame_count / loader.fps if loader.fps > 0 else 0.0

    def _image(self, state: ScriptState, file: Any = None) -> None:
        path = str(file or "")
        entry = self._images.get(path)
        if entry is None:
            if not os.path.isfile(path):
                self.host.warn_once(f"image:{path}", f"obj.load: image file '{path}' was not found.")
                return
            loader = PyImageLoader(path=path, image_generator=self._image_generator)
            entry = (loader, PyCompiledTextureFunc("aviutl_lua_image", loader.get_frame_for_pipeline))
            self._images[path] = entry
        loader, func = entry
        self._set_texture(state, func, None, loader.width, loader.height)

    def _text(self, state: ScriptState, text: Any = None, speed: Any = None, time: Any = None) -> None:
        text = "" if text is None else str(text)
        # TODO: 色・サイズ・フォントの制御文字は解釈していない
        if speed is not None and time is not None:
            text = text[: max(0, math.floor(float(speed) * float(time)))]
        font = state.font
        prepared = aperio_plugin.context.text_renderer.prepare_render_text(
            PyTextSpec(
                text=text,
                font_size=font.size,
                color=color_to_rgba(font.color),
                font_family=font.name,
                font_weight=400,
                max_width=None,
                line_spacing=1.0,
                char_spacing=0.0,
            )
        )
        if prepared is None:
            self._set_empty(state)
            return
        self._set_texture(state, self._text_func, prepared, prepared.width, prepared.height)

    def _figure(self, state: ScriptState, name: Any = None, color: Any = None, size: Any = None, line: Any = None) -> None:
        try:
            generator = aperio_plugin.plugin_manager.generators.get(FIGURE_GENERATOR, GeneratorKind.VIDEO_OBJECT)
        except GeneratorNotFoundError:
            self.host.warn_once("figure", f"obj.load: '{FIGURE_GENERATOR}' is not registered.")
            return
        name = str(name or "")
        # 省略した引数は図形オブジェクトの既定値に任せる
        args: dict[str, Any] = {"shape": FIGURE_SHAPES.get(name, name)}
        if color is not None:
            args["color"] = color_to_rgba(color)
        if size is not None:
            args["size"] = round(float(size))
        if line is not None:
            args["line_width"] = round(float(line))

        params = state.params
        reset = self._reset_result(state, 0, 0)
        if run_generator(
            state, generator, args, reset, params.canvas_width, params.canvas_height, "figure", discard_input=True
        ):
            state.has_image = True
            state.empty = False
        else:
            self._set_empty(state)

    def _layer(self, state: ScriptState, no: Any = None, effect: Any = None) -> None:
        if no is None:
            raise ValueError('obj.load("layer"): layer number is required')
        layer = math.floor(float(no))
        if not 1 <= layer <= 100:
            self._set_empty(state)
            return
        params = state.params
        state_store = aperio_plugin.context.store_manager.get_state()
        target = find_layer_item(state_store.timeline_items, layer - 1, params.frame_number)
        if target is None:
            return
        # TODO: link で使い回せるのは、このフレームで自分より先に処理されたアイテムだけ。
        #       後で処理されるレイヤーは見つからない扱いにしている
        structures = [target.object, *(target.effects if effect else [])]
        found = None
        for s in reversed(structures):
            found = params.structure_targets.get(s["id"])
            if found is not None:
                break
        if found is None:
            return

        # 読み込まれていた画像は捨て、対象の出力に差し替える
        linked = gpu_util.PyImageGenerateBuilder().add_linked(*found)
        state.builder = state.builder.add_parallel([linked], no_inputs=True)
        state.result = self._reset_result(state, found[1], found[2])
        state.has_image = True
        state.empty = False
        if effect:
            self._carry_effect_transform(state, target)

    @staticmethod
    def _carry_effect_transform(state: ScriptState, target: ItemStructure.Video) -> None:
        """
        b = true のとき、対象のエフェクトが積んだ座標・回転・拡大率・透明度を obj に残す(lua_load_layer_before.md §1.3)。
        対象の描画フィルタ(アイテム自身の値)は掛からないので、エフェクトの分だけを足す。
        """
        final = state.params.item_results.get(target.id)
        if final is None:
            return
        own = ItemResult.from_item(target)
        result = state.result
        result.pos = tuple(r + f - o for r, f, o in zip(result.pos, final.pos, own.pos))  # type: ignore[assignment]
        result.rotate = tuple(r + f - o for r, f, o in zip(result.rotate, final.rotate, own.rotate))  # type: ignore[assignment]
        result.scale = tuple(r * (f / o if o else 1.0) for r, f, o in zip(result.scale, final.scale, own.scale))  # type: ignore[assignment]
        result.alpha *= final.alpha / own.alpha if own.alpha else 1.0
        state.result = result

    # --- obj.setfont ---

    def setfont(self, name: Any = None, size: Any = None, type: Any = None, col1: Any = None, col2: Any = None) -> None:
        state = self.host.script_state()
        state.font.name = None if name is None else str(name)
        if size is not None:
            state.font.size = float(size)
        if col1 is not None:
            state.font.color = int(col1)
