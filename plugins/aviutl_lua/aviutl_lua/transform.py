"""ItemResult と Lua の ``obj.ox``〜``obj.aspect`` の相互変換。

Lua に見せる値は画面上の見かけの値で、``obj.x/y/z``(表示基準座標)からの差を ``obj.ox/oy/oz`` に入れる。
"""

from aperio.item_structures import ItemResult

from .obj_variables import scale_from, zoom_aspect

VALUE_KEYS = ("ox", "oy", "oz", "rx", "ry", "rz", "cx", "cy", "cz", "zoom", "alpha", "aspect")
"""スクリプトが書き換えられる obj.* の名前(``obj.`` を除いたもの)"""

type Vec3 = tuple[float, float, float]


def apparent_transform(result: ItemResult) -> tuple[Vec3, Vec3, tuple[float, float], float]:
    """
    画面上での見かけの (位置, 回転, 拡大率, 不透明度)を取得

    オフスクリーン描画済みなら、焼き込み後の pos の X/Y は焼き込んだ位置(offscreen_source.pos)からのずれなので足し合わせる。
    Z・回転・拡大率・不透明度は焼き込み後は合成で無視されるので、焼き込み前の値がそのまま見かけの値になる。
    """
    source = result.offscreen_source
    if not result.offscreen or source is None:
        return result.pos, result.rotate, result.scale, result.alpha
    sx, sy, sz = source.pos
    return (sx + result.pos[0], sy + result.pos[1], sz), source.rotate, source.scale, source.alpha


def values_from(result: ItemResult, base_pos: Vec3) -> dict[str, float]:
    """result の見かけの変形を、obj.ox〜obj.aspect の値にする。"""
    pos, rotate, scale, alpha = apparent_transform(result)
    zoom, aspect = zoom_aspect(*scale)
    return {
        "ox": pos[0] - base_pos[0],
        "oy": pos[1] - base_pos[1],
        "oz": pos[2] - base_pos[2],
        "rx": rotate[0],
        "ry": rotate[1],
        "rz": rotate[2],
        "cx": result.center_x,
        "cy": result.center_y,
        # TODO: ItemResult に center_z が無いので、常に 0 で計算する
        "cz": 0.0,
        "zoom": zoom,
        "alpha": alpha,
        "aspect": aspect,
    }


def apply_values(before: ItemResult, base_pos: Vec3, values: dict[str, float]) -> ItemResult:
    """before に obj.ox〜obj.aspect の値を反映したコピーを返す。"""
    result = before.copy()
    bx, by, bz = base_pos
    pos = (bx + values["ox"], by + values["oy"], bz + values["oz"])
    result.center_x = values["cx"]
    result.center_y = values["cy"]
    # TODO: ItemResult に center_z が無いので、obj.cz は反映しない

    source = before.offscreen_source
    if before.offscreen and source is not None:
        # 焼き込み後は焼き込んだ位置からの X/Y のずれと基点だけが合成に効く。
        # Z・回転・拡大率・不透明度は無視されるので書き戻さない
        result.pos = (pos[0] - source.pos[0], pos[1] - source.pos[1], before.pos[2])
        return result

    result.pos = pos
    result.rotate = (values["rx"], values["ry"], values["rz"])
    result.alpha = values["alpha"]
    # 負の拡大率などは zoom/aspect との往復で壊れるので、変わったときだけ計算し直す
    zoom, aspect = values["zoom"], values["aspect"]
    if (zoom, aspect) != zoom_aspect(*before.scale):
        result.scale = scale_from(zoom, aspect)
    return result
