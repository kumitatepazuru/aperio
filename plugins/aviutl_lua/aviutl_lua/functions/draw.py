"""obj.draw / obj.drawpoly(lua_draw.md)。

描くたびに、いまの画像を link で使い回す追加アイテム(AdditionalItem)を1つ積む。追加アイテムのオブジェクトは
非表示の `DrawObject` で、描いた時点の画像と変形(drawpoly なら射影変換のシェーダー)を返す。
"""

import math
import struct
from dataclasses import dataclass

import aperio_plugin
import numpy as np
from aperio import gpu_util
from aperio.item_structures import (
    AdditionalItem,
    GenerateStructure,
    GeneratorEvent,
    GeneratorInformation,
    ItemResult,
    ItemStructure,
)
from aperio_plugin.event_manager import event
from aperio_plugin.frame_builder import CAMERA_DISTANCE_RATIO
from aperio_plugin.plugin_base.generator_base import (
    GeneratorBuilderReturn,
    VideoGenerateParameters,
    VideoObjectGeneratorBase,
)

from ..constants import DRAW_GENERATOR_NAME, SHADER_DIR
from ..obj_variables import scale_from
from ..state import ScriptState
from ..transform import apply_values
from . import Host

type ImageSource = tuple[str, int, int] | str
"""描く画像: パイプラインの出力 (id, w, h) か、structure_targets で引く GenerateStructure.id"""


@dataclass
class DrawPayload:
    source: ImageSource
    result: ItemResult
    poly_params: bytes | None = None
    """drawpoly のとき、draw_poly.slang に渡すパラメーター"""


_PAYLOADS: dict[str, dict[str, DrawPayload]] = {}
"""スクリプトの structure_id → (追加アイテムのオブジェクトの id → 描くもの)。フレームごとに作り直す"""


def reset_payloads(structure_id: str) -> None:
    _PAYLOADS.pop(structure_id, None)


class DrawObject(VideoObjectGeneratorBase):
    """obj.draw / obj.drawpoly で積んだ追加アイテムの中身を描く、非表示のオブジェクト。"""

    def __init__(self) -> None:
        super().__init__()
        self.name = DRAW_GENERATOR_NAME
        self.display_name = "(内部)Lua の描画"
        self.description = "obj.draw / obj.drawpoly の分身"
        self.is_hidden = True
        with open(SHADER_DIR / "draw_poly.slang", encoding="utf-8") as f:
            self._poly_shader = gpu_util.PyCompiledShader.from_slang(
                "aviutl_lua_draw_poly", f.read(), aperio_plugin.context.image_generator
            )

    @event(type=GeneratorEvent.New)
    @event(type=GeneratorEvent.RequestStructure)
    def on_request_structure(self, _: dict) -> GeneratorInformation:
        return GeneratorInformation(
            display_name=self.display_name, duration_frames=None, max_frame=None, min_frame=None, structure=[]
        )

    def generate(self, params: VideoGenerateParameters) -> GeneratorBuilderReturn | None:
        # 追加アイテムのオブジェクトの id は "{スクリプトの structure_id}#draw{n}"
        script_id = params.structure_id.rsplit("#", 1)[0]
        payload = _PAYLOADS.get(script_id, {}).get(params.structure_id)
        if payload is None:
            return None
        source = payload.source
        target = params.structure_targets.get(source) if isinstance(source, str) else source
        if target is None:
            return None

        builder = gpu_util.PyImageGenerateBuilder().add_linked(*target)
        result = payload.result
        if payload.poly_params is None:
            result = result.with_size(target[1], target[2])
        else:
            builder = builder.add_shader(self._poly_shader, payload.poly_params, result.width, result.height)
        return GeneratorBuilderReturn(builder, result)


class DrawFunctions:
    def __init__(self, host: Host) -> None:
        self.host = host

    def _push(self, state: ScriptState, result: ItemResult, poly_params: bytes | None = None) -> None:
        source = state.current_image()
        if source is None:
            self.host.warn_once("draw-source", "obj.draw: the image to draw was not found. Skipping.")
            return
        params = state.params
        draw_id = state.next_structure_id("draw")
        _PAYLOADS.setdefault(params.structure_id, {})[draw_id] = DrawPayload(source, result, poly_params)

        item = params.item
        state.draws.append(
            AdditionalItem(
                item=ItemStructure.Video(
                    id=draw_id,
                    layer=item.layer,
                    start=item.start,
                    end=item.end,
                    x=item.x,
                    y=item.y,
                    scale=item.scale,
                    rotation=item.rotation,
                    alpha=item.alpha,
                    blend_mode=result.blend_mode,
                    object=GenerateStructure(id=draw_id, name=DRAW_GENERATOR_NAME, display_name="", parameters={}),
                    effects=[],
                ),
                behind=False,
            )
        )
        state.drawn = True

    def draw(self, ox=None, oy=None, oz=None, zoom=None, alpha=None, rx=None, ry=None, rz=None) -> None:
        state = self.host.script_state()
        w, h = state.image_size()
        if w == 0 or h == 0:
            return
        # 引数は Lua の obj.* に対する相対値(lua_draw.md §2)。描くたびに Lua から取り直すので累積しない
        values = state.values()
        values["ox"] += ox or 0.0
        values["oy"] += oy or 0.0
        values["oz"] += oz or 0.0
        values["zoom"] *= 1.0 if zoom is None else zoom
        values["alpha"] *= 1.0 if alpha is None else alpha
        values["rx"] += rx or 0.0
        values["ry"] += ry or 0.0
        values["rz"] += rz or 0.0
        result = apply_values(state.result, state.base_pos, values)
        result.additional_items = []
        self._push(state, result)

    def drawpoly(self, *args) -> None:
        state = self.host.script_state()
        if len(args) < 12 or any(a is None for a in args[:12]):
            raise ValueError("obj.drawpoly: 12 vertex coordinates are required")
        w, h = state.pixel_size()
        if w == 0 or h == 0:
            return
        vertices = [tuple(float(v) for v in args[i * 3 : i * 3 + 3]) for i in range(4)]
        if len(args) >= 20 and all(a is not None for a in args[12:20]):
            uv = [(min(max(float(args[12 + i * 2]), 0.0), w), min(max(float(args[13 + i * 2]), 0.0), h)) for i in range(4)]
        else:
            uv = [(0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))]
        alpha = 1.0 if len(args) < 21 or args[20] is None else float(args[20])

        params = state.params
        canvas_w, canvas_h = params.canvas_width, params.canvas_height
        screen = self._project(state, vertices, canvas_h)
        if screen is None:
            return
        points = [(x + canvas_w / 2, y + canvas_h / 2) for x, y in screen]

        x0 = max(0, math.floor(min(p[0] for p in points)))
        y0 = max(0, math.floor(min(p[1] for p in points)))
        x1 = min(canvas_w, math.ceil(max(p[0] for p in points)))
        y1 = min(canvas_h, math.ceil(max(p[1] for p in points)))
        if x1 <= x0 or y1 <= y0:
            return
        inverse = _homography(points, uv)
        if inverse is None:
            return

        values = state.values()
        out_w, out_h = x1 - x0, y1 - y0
        result = ItemResult(
            out_w,
            out_h,
            pos=(x0 + out_w / 2 - canvas_w / 2, y0 + out_h / 2 - canvas_h / 2, 0.0),
            alpha=values["alpha"] * alpha,
            blend_mode=state.result.blend_mode,
        )
        packed = struct.pack(
            "<20f4i",
            *inverse[0], 0.0,
            *inverse[1], 0.0,
            *inverse[2], 0.0,
            *points[0], *points[1],
            *points[2], *points[3],
            out_w, out_h, x0, y0,
        )  # fmt: skip
        self._push(state, result, packed)

    @staticmethod
    def _project(
        state: ScriptState, vertices: list[tuple[float, ...]], canvas_h: int
    ) -> list[tuple[float, float]] | None:
        """オブジェクトのローカル座標の頂点を、オブジェクトの変形と透視で画面座標(キャンバス中心が原点)へ送る。"""
        values = state.values()
        sx, sy = scale_from(values["zoom"], values["aspect"])
        # 頂点は描画フィルタ(アイテム自身)の拡大率を打ち消した画素単位(lua_draw.md §3)
        base_sx, base_sy = state.base.scale[0] / 100.0, state.base.scale[1] / 100.0
        sx = sx / base_sx if base_sx else 0.0
        sy = sy / base_sy if base_sy else 0.0

        rx, ry, rz = (math.radians(values[k]) for k in ("rx", "ry", "rz"))
        cx, sxr = math.cos(rx), math.sin(rx)
        cy, syr = math.cos(ry), math.sin(ry)
        cz, szr = math.cos(rz), math.sin(rz)
        # frame_builder.layer_params と同じ R = Rz * Ry * Rx
        rot = (
            (cz * cy, cz * syr * sxr - szr * cx, cz * syr * cx + szr * sxr),
            (szr * cy, szr * syr * sxr + cz * cx, szr * syr * cx - cz * sxr),
            (-syr, cy * sxr, cy * cx),
        )
        bx, by, bz = state.base_pos
        pos = (bx + values["ox"], by + values["oy"], bz + values["oz"])
        d = CAMERA_DISTANCE_RATIO * canvas_h

        out = []
        for x, y, z in vertices:
            # TODO: 頂点座標の原点を回転の中心(obj.cx, obj.cy)に合わせているが、原作の基準点は未確認
            q = ((x - values["cx"]) * sx, (y - values["cy"]) * sy, z * sx)
            wx, wy, wz = (sum(rot[r][c] * q[c] for c in range(3)) + pos[r] for r in range(3))
            if d + wz <= 0:
                return None
            k = d / (d + wz)
            out.append((wx * k, wy * k))
        return out


def _homography(dst: list[tuple[float, float]], src: list[tuple[float, float]]) -> list[list[float]] | None:
    """dst の4点を src の4点へ送るホモグラフィ(3x3)。退化していれば None。"""
    rows = []
    rhs = []
    for (x, y), (u, v) in zip(dst, src):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        rhs.extend([u, v])
    try:
        h = np.linalg.solve(np.array(rows, dtype=np.float64), np.array(rhs, dtype=np.float64))
    except np.linalg.LinAlgError:
        return None
    return [[h[0], h[1], h[2]], [h[3], h[4], h[5]], [h[6], h[7], 1.0]]
