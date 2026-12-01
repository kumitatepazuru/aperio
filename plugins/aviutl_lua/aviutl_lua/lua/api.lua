-- AviUtl 互換の obj.* 関数と RGB / HSV などのグローバル関数。
-- 実体の多くは Python 側(aviutl_lua/functions/*.py)で、ここは引数と戻り値の受け渡しをする薄いラッパー。
-- 受け渡しの仕組みは aviutl_lua/bridge.py を参照。
local A = __aviutl
local floor = math.floor

local function push(v)
  local t = type(v)
  if t == "number" then A.arg_num(v)
  elseif t == "string" then A.arg_str(v)
  elseif t == "boolean" then A.arg_bool(v)
  elseif t == "nil" then A.arg_nil()
  else A.arg_other(t) end
end

local function results(n)
  local r = {}
  for i = 1, n do
    local t = A.ret_type(i)
    if t == "number" then r[i] = A.ret_num(i)
    elseif t == "string" then r[i] = A.ret_str(i)
    elseif t == "boolean" then r[i] = A.ret_bool(i) end
  end
  return unpack(r, 1, n)
end

-- Python 側の関数 name を呼ぶ
local function call(name, ...)
  A.begin(name)
  for i = 1, select("#", ...) do push((select(i, ...))) end
  return results(A.finish())
end

local VARS = { "ox", "oy", "oz", "rx", "ry", "rz", "cx", "cy", "cz", "zoom", "alpha", "aspect" }

-- Lua の obj.ox〜obj.aspect を Python 側へ渡す
local function sync_in()
  A.sync_in(obj.ox, obj.oy, obj.oz, obj.rx, obj.ry, obj.rz, obj.cx, obj.cy, obj.cz, obj.zoom, obj.alpha, obj.aspect)
end

-- Python 側の変形と画像サイズを Lua の obj へ書き戻す
local function sync_out()
  for _, k in ipairs(VARS) do obj[k] = A.get_var(k) end
  obj.w = A.get_var("w")
  obj.h = A.get_var("h")
end

-- 未実装の関数。初回だけ警告を出す
local function unsupported(name, ...)
  call("unsupported", name)
  return ...
end

------------------------------------------------------------------------
-- 描画
------------------------------------------------------------------------

function obj.draw(ox, oy, oz, zoom, alpha, rx, ry, rz)
  sync_in()
  call("draw", ox, oy, oz, zoom, alpha, rx, ry, rz)
end

function obj.drawpoly(...)
  sync_in()
  call("drawpoly", ...)
end

function obj.effect(...)
  sync_in()
  call("effect", ...)
  sync_out()
end

function obj.load(...)
  sync_in()
  local r = { call("load", ...) }
  sync_out()
  return unpack(r)
end

function obj.setfont(name, size, type, col1, col2)
  call("setfont", name, size, type, col1, col2)
end

-- TODO: テキストオブジェクトの中の制御文字としての obj.mes は今は実装しない
function obj.mes(text) unsupported("obj.mes") end
mes = obj.mes

-- TODO: フレームバッファ(自動破棄されないヒープテクスチャ)が無いので obj.filter は実装しない
function obj.filter(...) unsupported("obj.filter") end

-- TODO: ヒープテクスチャが無く tempbuffer / cache を持ち越せないので obj.copybuffer は実装しない
function obj.copybuffer(dst, src) return unsupported("obj.copybuffer", false) end

-- TODO: アンカーの表示とドラッグは UI 側の機能なので今は実装しない
function obj.setanchor(name, num, ...) return unsupported("obj.setanchor", 0) end

------------------------------------------------------------------------
-- 値の取得・設定
------------------------------------------------------------------------

function obj.rand(st, ed, seed, frame)
  return call("rand", st, ed, seed, frame)
end
rand = obj.rand

function obj.setoption(name, ...)
  call("setoption", name, ...)
end

function obj.getoption(name, ...)
  if name == "camera_param" then
    -- TODO: カメラ制御が無いので、カメラ制御の外で返る固定値(lua_options.md §7.1)を返す。d だけ 4096 倍なのも原作どおり
    return { x = 0, y = 0, z = -1024, tx = 0, ty = 0, tz = 0, rz = 0, ux = 0, uy = -1, uz = 0, d = 4194304 }
  end
  return call("getoption", name, ...)
end

function obj.getvalue(target, time, section)
  return call("getvalue", target, time, section)
end

function obj.getpixel(...)
  -- TODO: 座標を指定したピクセル情報の取得は未実装(引数なしのピクセル数だけ)
  if select("#", ...) > 0 then return unsupported("obj.getpixel(x, y)") end
  return call("getpixel")
end

function obj.getpoint(target, option)
  return call("getpoint", target, option)
end

function obj.getinfo(name, ...)
  return call("getinfo", name, ...)
end

function obj.getaudio(buf, file, type, size)
  local n, rate = call("getaudio", file, type, size)
  if n == nil then return end
  local t = buf
  if t == nil then t = {} end
  for i = 1, n do t[i] = A.data(i) end
  if buf == nil then return n, rate, t end
  return n, rate
end

------------------------------------------------------------------------
-- 計算(Lua だけで完結する)
------------------------------------------------------------------------

-- 連続した点 p0〜p3 から time(0〜1) に応じた p1〜p2 間の座標を Catmull-Rom で求める
function obj.interpolation(time, ...)
  local n = select("#", ...)
  if n ~= 4 and n ~= 8 and n ~= 12 then
    error("obj.interpolation: expected 4, 8 or 12 coordinates, got " .. n, 2)
  end
  local dim = n / 4
  local p = { ... }
  local t, t2, t3 = time, time * time, time * time * time
  local out = {}
  for d = 1, dim do
    local p0, p1, p2, p3 = p[d], p[dim + d], p[dim * 2 + d], p[dim * 3 + d]
    out[d] = 0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2 + (-p0 + 3 * p1 - 3 * p2 + p3) * t3)
  end
  return unpack(out, 1, dim)
end

local function clamp(v, lo, hi)
  if v < lo then return lo elseif v > hi then return hi end
  return v
end

local function round(v) return floor(v + 0.5) end

-- 6 引数で呼ばれたときの補間の割合(オブジェクトの時間経過)
local function progress()
  if obj.totaltime and obj.totaltime > 0 then return clamp(obj.time / obj.totaltime, 0, 1) end
  return 0
end

local function pack_rgb(r, g, b)
  r, g, b = clamp(round(r), 0, 255), clamp(round(g), 0, 255), clamp(round(b), 0, 255)
  return r * 65536 + g * 256 + b
end

local function unpack_rgb(col)
  col = floor(col) % 16777216
  return floor(col / 65536), floor(col / 256) % 256, col % 256
end

function RGB(r, g, b, r2, g2, b2)
  if g == nil then return unpack_rgb(r) end
  if r2 ~= nil then
    local t = progress()
    return pack_rgb(r + (r2 - r) * t, g + (g2 - g) * t, b + (b2 - b) * t)
  end
  return pack_rgb(r, g, b)
end

local function hsv_to_rgb(h, s, v)
  h = h % 360
  s, v = clamp(s, 0, 100) / 100, clamp(v, 0, 100) / 100
  local c = v * s
  local x = c * (1 - math.abs((h / 60) % 2 - 1))
  local m = v - c
  local r, g, b
  if h < 60 then r, g, b = c, x, 0
  elseif h < 120 then r, g, b = x, c, 0
  elseif h < 180 then r, g, b = 0, c, x
  elseif h < 240 then r, g, b = 0, x, c
  elseif h < 300 then r, g, b = x, 0, c
  else r, g, b = c, 0, x end
  return (r + m) * 255, (g + m) * 255, (b + m) * 255
end

local function rgb_to_hsv(r, g, b)
  r, g, b = r / 255, g / 255, b / 255
  local mx, mn = math.max(r, g, b), math.min(r, g, b)
  local d = mx - mn
  local h = 0
  if d > 0 then
    if mx == r then h = 60 * (((g - b) / d) % 6)
    elseif mx == g then h = 60 * ((b - r) / d + 2)
    else h = 60 * ((r - g) / d + 4) end
  end
  local s = mx > 0 and d / mx or 0
  return round(h) % 360, round(s * 100), round(mx * 100)
end

function HSV(h, s, v, h2, s2, v2)
  if s == nil then return rgb_to_hsv(unpack_rgb(h)) end
  if h2 ~= nil then
    local t = progress()
    h, s, v = h + (h2 - h) * t, s + (s2 - s) * t, v + (v2 - v) * t
  end
  return pack_rgb(hsv_to_rgb(h, s, v))
end

-- 32bit のビット演算。LuaJIT の bit ライブラリがあればそれを使う
local bitlib = rawget(_G, "bit")

local function tobit(x)
  x = floor(x) % 4294967296
  if x >= 2147483648 then x = x - 4294967296 end
  return x
end

local function bitop(a, b, f)
  a, b = floor(a) % 4294967296, floor(b) % 4294967296
  local r, p = 0, 1
  for _ = 1, 32 do
    local x, y = a % 2, b % 2
    if f(x, y) then r = r + p end
    a, b, p = (a - x) / 2, (b - y) / 2, p * 2
  end
  return tobit(r)
end

if bitlib then
  function OR(a, b) return bitlib.bor(tobit(a), tobit(b)) end
  function AND(a, b) return bitlib.band(tobit(a), tobit(b)) end
  function XOR(a, b) return bitlib.bxor(tobit(a), tobit(b)) end
  function SHIFT(a, s)
    s = floor(s)
    if s >= 0 then return bitlib.lshift(tobit(a), s) end
    return bitlib.arshift(tobit(a), -s)
  end
else
  function OR(a, b) return bitop(a, b, function(x, y) return x == 1 or y == 1 end) end
  function AND(a, b) return bitop(a, b, function(x, y) return x == 1 and y == 1 end) end
  function XOR(a, b) return bitop(a, b, function(x, y) return x ~= y end) end
  function SHIFT(a, s)
    s = floor(s)
    if s >= 0 then return tobit(tobit(a) * 2 ^ s) end
    return floor(tobit(a) / 2 ^ -s)
  end
end
