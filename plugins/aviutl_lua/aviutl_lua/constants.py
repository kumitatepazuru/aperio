"""プラグイン全体で使う定数。"""

from pathlib import Path

import aperio_plugin

PLUGIN_NAME = "aviutl_lua"

SCRIPTS_DIR = Path(aperio_plugin.context.dirs.data_dir) / "scripts"
"""AviUtl スクリプト(.anm/.obj)を置くフォルダ"""

PACKAGE_DIR = Path(__file__).parent
LUA_DIR = PACKAGE_DIR / "lua"
SHADER_DIR = PACKAGE_DIR / "shaders"

DRAW_GENERATOR_NAME = f"{PLUGIN_NAME}._draw"
"""obj.draw / obj.drawpoly の分身を描く非表示のオブジェクトジェネレーター"""
