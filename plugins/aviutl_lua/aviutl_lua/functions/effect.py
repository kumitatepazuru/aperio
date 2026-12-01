"""obj.effect(name, param1, value1, ...): AviUtl のフィルタ効果名から Aperio のエフェクトを呼ぶ。

名前とパラメータ名の対応は effect_map.json。値は呼び出し先の RequestStructure の型に合わせて変換する。
"""

import json
from functools import cache
from typing import Any

import aperio_plugin
from aperio import gpu_util
from aperio.item_structures import GeneratorEvent, ItemResult, RequestStructureParameter
from aperio_plugin.frame_builder import apply_generate_result
from aperio_plugin.generator_registry import GeneratorNotFoundError
from aperio_plugin.plugin_base.generator_base import GeneratorKind, VideoGenerateParameters, VideoGeneratorBase

from ..constants import PACKAGE_DIR
from ..state import ScriptState
from . import Host

RSP = RequestStructureParameter


@cache
def effect_map() -> dict[str, dict[str, Any]]:
    with open(PACKAGE_DIR / "effect_map.json", encoding="utf-8") as f:
        return json.load(f)


def default_args(generator_name: str) -> tuple[dict[str, Any], dict[str, RequestStructureParameter]]:
    """呼び出し先のパラメータの既定値と、id → パラメータ定義。"""
    info = aperio_plugin.plugin_manager.call_event(generator_name, GeneratorEvent.RequestStructure, {})
    defaults: dict[str, Any] = {}
    structures: dict[str, RequestStructureParameter] = {}
    for p in info.structure:
        pid: str = getattr(p, "id")
        structures[pid] = p
        default = getattr(p, "default_value", None)
        if default is not None:
            defaults[pid] = list(default) if isinstance(default, tuple) else default
    return defaults, structures


def convert_value(structure: RequestStructureParameter, value: Any) -> Any:
    """Lua の値を、パラメータ定義の型の値にする。"""
    match structure:
        case RSP.Bool():
            return value if isinstance(value, bool) else bool(value)
        case RSP.Color():
            col = int(value) & 0xFFFFFF
            return ((col >> 16 & 0xFF) / 255, (col >> 8 & 0xFF) / 255, (col & 0xFF) / 255, 1.0)
        case RSP.Int() | RSP.Vec2Int() | RSP.Vec3Int() | RSP.Vec4Int():
            return round(float(value))
        case RSP.Float() | RSP.Vec2Float() | RSP.Vec3Float() | RSP.Vec4Float():
            return float(value)
        case _:
            return value if isinstance(value, str) else str(value)


def run_generator(
    state: ScriptState,
    generator: VideoGeneratorBase,
    args: dict[str, Any],
    item_result: ItemResult,
    width: int,
    height: int,
    kind: str,
    discard_input: bool = False,
) -> bool:
    """
    ジェネレーターを入れ子に呼び、結果を state に積む。何も返さなかった(スキップ)なら False。
    入れ子のジェネレーターが積んだ追加アイテムは扱えないので捨てる。

    Args:
        discard_input: いまの画像を捨て、入力無しで生成させる(オブジェクトのジェネレーターを呼ぶ obj.load 用)。
            オブジェクトのシェーダーは入力テクスチャを持たないので、前段の画像を渡すと形が食い違う
    """
    params = state.params
    before_additional = item_result.additional_items
    nested = VideoGenerateParameters(
        frame_number=params.frame_number,
        item=params.item,
        args=args,
        width=width,
        height=height,
        structure_id=state.next_structure_id(kind),
        item_result=item_result,
        canvas_width=params.canvas_width,
        canvas_height=params.canvas_height,
        parent_id=params.parent_id,
        item_results=params.item_results,
        structure_targets=params.structure_targets,
    )
    result = generator.generate(nested)
    if result is None:
        return False
    new_result = result if isinstance(result, ItemResult) else result.item_result
    if not isinstance(result, ItemResult):
        if discard_input:
            # いまの画像を捨て、生成したステップを入力無しで実行する
            generated = apply_generate_result(gpu_util.PyImageGenerateBuilder(), result)
            state.builder = state.builder.add_parallel([generated], no_inputs=True)
        else:
            state.builder = apply_generate_result(state.builder, result)
    # TODO: 入れ子のエフェクトが積んだ追加アイテム(シャドーの「影を別オブジェクトで描画」など)は、
    #       link 先の structure_id が登録されないので扱えない。捨てる
    new_result.additional_items = before_additional
    state.result = new_result
    return True


class EffectFunctions:
    def __init__(self, host: Host) -> None:
        self.host = host

    def effect(self, name: Any = None, *pairs: Any) -> None:
        if name is None:
            # TODO: 引数なしの effect()(スクリプトより後ろのエフェクトをその場で実行する)は、
            #       マネージャーの後回しフラグが無いので未実装
            self.host.warn_once("effect()", "obj.effect() without arguments is not supported yet.")
            return
        state = self.host.script_state()
        if not state.has_image or state.empty:
            return

        entry = effect_map().get(str(name))
        if entry is None:
            self.host.warn_once(f"effect:{name}", f"obj.effect: '{name}' is not mapped to an Aperio effect. Skipping.")
            return
        generator_name = entry["generator"]
        try:
            generator = aperio_plugin.plugin_manager.generators.get(generator_name, GeneratorKind.VIDEO_EFFECT)
        except GeneratorNotFoundError:
            self.host.warn_once(f"effect:{name}", f"obj.effect: '{generator_name}' for '{name}' is not registered. Skipping.")
            return

        args, structures = default_args(generator_name)
        mapping: dict[str, str] = entry["params"]
        for i in range(0, len(pairs) - 1, 2):
            param, value = pairs[i], pairs[i + 1]
            target = mapping.get(str(param))
            if target is None or value is None:
                self.host.warn_once(f"effect:{name}:{param}", f"obj.effect: parameter '{param}' of '{name}' is not supported. Ignored.")
                continue
            # "center[0]" のように Vec のパラメータの成分を指すこともある
            pid, _, index = target.partition("[")
            structure = structures.get(pid)
            if structure is None:
                continue
            converted = convert_value(structure, value)
            if index:
                vec = list(args.get(pid, ()))
                i_component = int(index.rstrip("]"))
                while len(vec) <= i_component:
                    vec.append(0)
                vec[i_component] = converted
                args[pid] = vec
            else:
                args[pid] = converted

        current = state.result.copy()
        run_generator(state, generator, args, current, current.width, current.height, "effect")
