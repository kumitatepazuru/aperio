// obj.drawpoly: 入力画像の任意の四角形(UV)を、画面上の任意の四角形へ射影変換で貼る。
// 出力は四角形の外接矩形で、外側は透明。
// h0〜h2 は「出力の画面座標(キャンバスのピクセル座標) → 入力画像のピクセル座標」のホモグラフィの行。

struct PolyParams {
    float4 h0;
    float4 h1;
    float4 h2;
    float4 q01; // 頂点0, 1 (キャンバスのピクセル座標)
    float4 q23; // 頂点2, 3
    int out_w;
    int out_h;
    int offset_x; // 出力の左上がキャンバスのどこか
    int offset_y;
};

struct InputTextures { Texture2D<float4> tex0; };
[vk::binding(0, 0)]
ParameterBlock<InputTextures> inputs;

struct EffectResources {
    [vk::image_format(APERIO_IMAGE_FORMAT)]
    RWTexture2D<float4> outputTex;
    StructuredBuffer<PolyParams> params;
};
[vk::binding(0, 1)]
ParameterBlock<EffectResources> res;

float4 load_or_zero(Texture2D<float4> tex, int2 p, int2 dims) {
    if (p.x < 0 || p.y < 0 || p.x >= dims.x || p.y >= dims.y) {
        return float4(0.0, 0.0, 0.0, 0.0);
    }
    return tex.Load(int3(p, 0));
}

// 範囲外のテクセルを透明として扱うバイリニア
float4 bilinear_transparent(Texture2D<float4> tex, float2 src) {
    uint dimsU, dimsV;
    tex.GetDimensions(dimsU, dimsV);
    let dims = int2(dimsU, dimsV);
    let s0 = floor(src);
    let frac = src - s0;
    let i0 = int2(s0);
    let c00 = load_or_zero(tex, i0, dims);
    let c10 = load_or_zero(tex, i0 + int2(1, 0), dims);
    let c01 = load_or_zero(tex, i0 + int2(0, 1), dims);
    let c11 = load_or_zero(tex, i0 + int2(1, 1), dims);
    return lerp(lerp(c00, c10, frac.x), lerp(c01, c11, frac.x), frac.y);
}

float edge(float2 a, float2 b, float2 p) {
    return (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x);
}

[shader("compute")]
[numthreads(16, 16, 1)]
void main(uint3 global_id : SV_DispatchThreadID) {
    let prm = res.params[0];
    let o = int2(global_id.xy);
    if (o.x >= prm.out_w || o.y >= prm.out_h) {
        return;
    }

    let p = float2(o + int2(prm.offset_x, prm.offset_y)) + float2(0.5, 0.5);
    let v0 = prm.q01.xy;
    let v1 = prm.q01.zw;
    let v2 = prm.q23.xy;
    let v3 = prm.q23.zw;
    let e0 = edge(v0, v1, p);
    let e1 = edge(v1, v2, p);
    let e2 = edge(v2, v3, p);
    let e3 = edge(v3, v0, p);
    // 頂点の並びはどちら回りでも描く(裏面を描かない culling は未実装)
    let inside = (e0 >= 0.0 && e1 >= 0.0 && e2 >= 0.0 && e3 >= 0.0) || (e0 <= 0.0 && e1 <= 0.0 && e2 <= 0.0 && e3 <= 0.0);
    if (!inside) {
        res.outputTex[o] = float4(0.0, 0.0, 0.0, 0.0);
        return;
    }

    let hp = float3(p, 1.0);
    let uvw = float3(dot(prm.h0.xyz, hp), dot(prm.h1.xyz, hp), dot(prm.h2.xyz, hp));
    if (abs(uvw.z) < 1e-12) {
        res.outputTex[o] = float4(0.0, 0.0, 0.0, 0.0);
        return;
    }
    // テクセル中心基準に半画素ずらす
    let uv = uvw.xy / uvw.z - float2(0.5, 0.5);
    res.outputTex[o] = bilinear_transparent(inputs.tex0, uv);
}
