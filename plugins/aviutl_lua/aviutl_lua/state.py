"""1回のスクリプト実行の間だけ持つ状態。"""

from dataclasses import dataclass, field

from aperio import gpu_util
from aperio.item_structures import AdditionalItem, ItemResult, ItemStructure
from aperio_plugin.frame_builder import last_leaf_id
from aperio_plugin.plugin_base.generator_base import VideoGenerateParameters

from .transform import Vec3, apply_values, values_from


@dataclass
class FontSetting:
    """obj.setfont の設定。obj.load("text") で使う。"""

    name: str | None = None
    size: float = 48.0
    # TODO: 装飾の種類(type)と影・縁の色(col2)は base のテキスト描画に影・縁取りが無いので反映していない
    color: int = 0xFFFFFF


@dataclass
class ScriptState:
    params: VideoGenerateParameters
    base: ItemStructure.Video
    """表示基準座標(描画フィルタ相当)を取るアイテム"""
    result: ItemResult
    """スクリプトのここまでの結果。画像の大きさ・変形・ブレンドモードなど"""
    has_image: bool
    """オブジェクトが画像を持っているか。カスタムオブジェクトは obj.load するまで持たない"""
    builder: gpu_util.PyImageGenerateBuilder = field(default_factory=gpu_util.PyImageGenerateBuilder)
    """obj.effect / obj.load で積んだ GPU のステップ"""
    empty: bool = False
    """obj.load で 0×0 の画像になった(最後に描かない)"""
    draws: list[AdditionalItem] = field(default_factory=list)
    drawn: bool = False
    """
    'frm' へ描いた印(lua_draw.md §2.1)。立っていればスクリプト終了後に本体を描かない。
    原作は描いた最大寸法も記録するが、それは透明な代役の大きさにしか使われないので持たない。
    """
    font: FontSetting = field(default_factory=FontSetting)
    nested_count: int = 0
    """obj.effect / obj.load で入れ子に呼んだジェネレーターの数(structure_id の採番用)"""

    @property
    def base_pos(self) -> Vec3:
        """表示基準座標(obj.x, obj.y, obj.z)。ItemStructure に z は無いので 0。"""
        return self.base.x, self.base.y, 0.0

    def values(self) -> dict[str, float]:
        return values_from(self.result, self.base_pos)

    def set_values(self, values: dict[str, float]) -> None:
        self.result = apply_values(self.result, self.base_pos, values)

    def image_size(self) -> tuple[float, float]:
        """obj.w, obj.h に入れる値。"""
        if not self.has_image or self.empty:
            return 0.0, 0.0
        sx, sy = self.result.scale
        return self.result.width * sx, self.result.height * sy

    def pixel_size(self) -> tuple[int, int]:
        """obj.getpixel() の値(画像そのもののピクセル数)。"""
        if not self.has_image or self.empty:
            return 0, 0
        return self.result.width, self.result.height

    def discard_image(self) -> None:
        """
        いまの画像を捨て、次に積むステップが入力無し(テクスチャ0枚)で始まるようにする(obj.load の「読み込まれていた画像は破棄」)。
        ブランチが0個の並列ステップは、状態を空にして何も出力しないことを使っている。
        末尾に残ると出力の id が引けなくなるので、必ずこの直後に画像を作るステップを積むこと。
        """
        self.builder = self.builder.add_parallel([])

    def next_structure_id(self, kind: str) -> str:
        self.nested_count += 1
        return f"{self.params.structure_id}#{kind}{self.nested_count}"

    def current_image(self) -> tuple[str, int, int] | str | None:
        """
        いまの画像を指すもの。自分で積んだステップがあればその出力 (パイプラインid, w, h)、
        無ければ直前のステップの GenerateStructure.id(後で structure_targets から引く)。
        """
        id_tree = self.builder.get_id_tree()
        if id_tree:
            return last_leaf_id(id_tree), self.result.width, self.result.height
        structures = [self.params.item.object, *self.params.item.effects]
        ids = [s["id"] for s in structures]
        if self.params.structure_id not in ids:
            return None
        index = ids.index(self.params.structure_id)
        return ids[index - 1] if index > 0 else None
