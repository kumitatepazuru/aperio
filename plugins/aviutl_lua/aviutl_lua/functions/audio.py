"""obj.getaudio(buf, file, type[, size])(lua_getaudio.md)。

いま描いているフレーム1枚分の音声をモノラル 16bit に畳み、PCM のまま、または周波数解析して返す。
fourier / spectrum の計算は exedit-inspect の verify_lua_getaudio.py の参照実装(原作と全要素一致を確認済み)を移植したもの。
"""

import cmath
import math
from functools import cache
from typing import Any

import aperio_plugin
import numpy as np
import numpy.typing as npt
from aperio.avloader import PyAudioLoader
from aperio.item_structures import ItemStructure
from aperio_plugin.audio_renderer import AudioRenderer

from . import Host

DEFAULT_SIZE = 4096
FFT_SIZE = 2048
BANDS = 512


def _frame_range(frame: int, rate: int, fps: float) -> tuple[int, int]:
    """フレーム frame の1枚分のサンプル区間 [start, end)。"""
    return math.trunc(frame * rate / fps), math.trunc((frame + 1) * rate / fps)


def to_mono_int16(samples: npt.NDArray[np.float32]) -> npt.NDArray[np.int64]:
    """(チャンネル数 × サンプル数) の float を 16bit 整数にして、ステレオなら (L+R)/2 を0方向切り捨てで畳む。"""
    ints = np.clip(np.round(samples.astype(np.float64) * 32768.0), -32768, 32767).astype(np.int64)
    if ints.shape[0] == 2:
        total = ints[0] + ints[1]
        return np.where(total < 0, -((-total) // 2), total // 2)
    # TODO: 3チャンネル以上のときの畳み方は未解析。先頭のチャンネルだけ使う
    return ints[0]


@cache
def _twiddles(n: int) -> npt.NDArray[np.complex128]:
    # 参照実装と同じ値になるよう cmath で作る
    return np.array([cmath.exp(-2j * math.pi * k / n) for k in range(n // 2)], dtype=np.complex128)


def _fft(x: npt.NDArray[np.complex128]) -> npt.NDArray[np.complex128]:
    """参照実装(verify_lua_getaudio.py の fft)と同じ順序で計算する radix-2 FFT。"""
    n = len(x)
    if n == 1:
        return x.astype(np.complex128)
    even, odd = _fft(x[0::2]), _fft(x[1::2])
    tw = _twiddles(n) * odd
    return np.concatenate([even + tw, even - tw])


def _block(src: npt.NDArray[np.int64], start: int) -> npt.NDArray[np.complex128]:
    n = len(src)
    index = (np.arange(FFT_SIZE) + start) % n
    return _fft((src[index] / 32768.0).astype(np.complex128))


def fourier(src: npt.NDArray[np.int64]) -> list[int]:
    """2048 点 FFT の振幅。最後のブロックだけ残る(lua_getaudio.md §3.1)。"""
    n = len(src)
    start = FFT_SIZE * ((n - 1) // FFT_SIZE)
    spectrum = _block(src, start)[: FFT_SIZE // 2]
    return [min(max(math.trunc(48 * abs(c)), 0), 32767) for c in spectrum]


def _fill_dips(p: list[float], n: int = BANDS) -> list[float]:
    q = list(p)
    for i in range(1, n - 1):
        q[i] = max(p[i], min(p[i - 1], p[i + 1]))
    return q


def _bands(p: list[float], n: int = BANDS) -> list[float]:
    """帯域 j = [e(j/n), e((j+1)/n)] で P(⌊t⌋) を積分。幅 < 1 の帯域は左端での線形補間 × 幅。"""
    q = 384 ** (1 / n)
    a = s = 2.0
    out = []
    for i in range(n):
        a = q * a
        e = ((i + 1) / n) ** 9 * 256 + a
        width = e - s
        if width < 1:
            k = int(s)
            w = (k + 1) - s
            v = (w * p[k] + (1 - w) * p[k + 1]) * width
        else:
            v, cur = 0.0, s
            k0 = int(s)
            if k0 != s:
                v += (k0 + 1 - s) * p[k0]
                cur = float(k0 + 1)
            lo, hi = int(cur), int(e)
            for k in range(lo, hi):
                v += p[k]
            if hi > lo:
                cur = float(hi)
            if e > cur:
                v += (e - cur) * p[int(cur)]
        out.append(v)
        s = e
    return out


def _smooth(src: list[int], r: int, b: int) -> list[int]:
    n = len(src)
    out = []
    for i in range(n):
        acc = wsum = 0
        for j in range(max(i - r, 0), min(i + r, n - 1) + 1):
            w = (r + 1) * 256 - abs(j - i) * (b + 256)
            acc += src[j] * w
            wsum += w
        out.append(int(acc / wsum))
    return out


def spectrum(src: npt.NDArray[np.int64], size: int) -> list[int]:
    """対数ぎみの帯域ごとの振幅(lua_getaudio.md §3.2)。"""
    n = len(src)
    levels = [0] * BANDS
    for start in range(0, n, FFT_SIZE):
        x = _block(src, start)
        # [1024] は FFT の実部をそのまま使う(参照実装と同じ)
        p = [float(abs(c) ** 2) for c in x[: FFT_SIZE // 2]] + [float(x[FFT_SIZE // 2].real)]
        for j, v in enumerate(_bands(_fill_dips(p))):
            c = -64 - int(math.sqrt(v) * -48.0)
            levels[j] = max(levels[j], min(max(c, 0), 32767))
    # 原作は size > 512 の補間で作業配列の外(前回の呼び出しの残り)を読むが、その値は 0 とする
    s1 = _smooth(levels, 1, 0) + [0]
    if size > BANDS:
        mid = []
        for i in range(size):
            t = i * float(BANDS) / size
            k = int(t)
            w = (k + 1) - t
            mid.append(int(s1[k + 1] * (1 - w) + s1[k] * w))
    else:
        mid = [0] * size
        for j in range(BANDS):
            k = (256 + j * size) >> 9
            if k < size:
                mid[k] = max(mid[k], s1[j])
    m = size * 2
    if m >= 256:
        return _smooth(mid, m >> 8, 0)
    if m >= 32:
        return _smooth(mid, 1, 256 - m)
    return mid


class AudioFunctions:
    def __init__(self, host: Host, set_data: Any) -> None:
        self.host = host
        self._set_data = set_data
        """Lua へ渡す数値列を設定する関数(LuaBridge.data への代入)"""
        self._loaders: dict[str, PyAudioLoader] = {}
        self._renderer: AudioRenderer | None = None

    def getaudio(self, file: Any = None, type: Any = None, size: Any = None) -> tuple[int, int] | None:
        if file is None:
            raise ValueError("obj.getaudio: file is required")
        if not isinstance(type, str):
            raise ValueError("obj.getaudio: type must be a string")
        count = DEFAULT_SIZE if size is None else math.floor(float(size))
        if count < 1:
            return None

        loaded = self._audio_buffer() if file == "audiobuffer" else self._file(str(file))
        if loaded is None:
            return None
        samples, rate = loaded

        if type == "spectrum":
            values = spectrum(samples, min(count, 1024))
        elif type == "fourier":
            values = fourier(samples)
        else:
            values = samples[: min(len(samples), count)].tolist()
        self._set_data(values)
        return len(values), rate

    def _file(self, path: str) -> tuple[npt.NDArray[np.int64], int] | None:
        """オブジェクトの先頭をファイルの先頭に合わせた、いまのフレーム1枚分。"""
        loader = self._loaders.get(path)
        if loader is None:
            try:
                loader = PyAudioLoader(path=path)
            except Exception:
                self.host.warn_once(f"audio:{path}", f"obj.getaudio: cannot open '{path}'.")
                return None
            self._loaders[path] = loader
        fps = aperio_plugin.context.store_manager.get_state().frame_state.fps
        params = self.host.script_state().params
        rate = loader.sampling_rate
        start, end = _frame_range(params.frame_number - params.item.start, rate, fps)
        n = end - start
        if n <= 0:
            return None
        raw = loader.get_audio(start, n, sample_rate=rate, channels=loader.chs)
        if raw.shape[1] < n:
            # 読めなかった分はゼロ
            raw = np.concatenate([raw, np.zeros((raw.shape[0], n - raw.shape[1]), dtype=raw.dtype)], axis=1)
        return to_mono_int16(raw[:, :n]), rate

    def _audio_buffer(self) -> tuple[npt.NDArray[np.int64], int] | None:
        """編集中のプロジェクトの音声の、いまの絶対フレーム1枚分(タイムラインの音声をミックスし直す)。"""
        state = aperio_plugin.context.store_manager.get_state()
        audio_items: list[ItemStructure] = [item for item in state.timeline_items if isinstance(item, ItemStructure.Audio)]
        if not audio_items:
            # プロジェクトに音声が無い
            return None
        if self._renderer is None:
            self._renderer = AudioRenderer(aperio_plugin.context, aperio_plugin.plugin_manager.generators)
        fps = state.frame_state.fps
        rate = int(state.audio_state.sample_rate)
        channels = int(state.audio_state.channels)
        start, end = _frame_range(self.host.script_state().params.frame_number, rate, fps)
        n = end - start
        if n <= 0:
            return None
        mixed = self._renderer.render(audio_items, rate, channels, start / rate, n)
        return to_mono_int16(mixed), rate
