// 1フレームの中で使い終わったテクスチャがプールで使い回されることを確かめる。
// 以前はテクスチャがフレームの終わりまで返されず、ステップの数だけテクスチャが増えていた
// (多数のレイヤーを合成するとキャンバス大のテクスチャがレイヤーの数だけ確保され、GPU メモリを数GB使っていた)。

use aperio_gpu::compiled_shader::CompiledShader;
use aperio_gpu::image_generate_builder::ImageGenerateBuilder;
use aperio_gpu::image_generator::layout::InputArity;
use aperio_gpu::image_generator::ImageGenerator;
use aperio_gpu::ImagePixelFormat;

const STEPS: usize = 32;

#[test]
fn reuses_released_textures_within_a_frame() {
    let rt = tokio::runtime::Runtime::new().expect("failed to build a tokio runtime");
    rt.block_on(run());
}

async fn run() {
    let generator = match ImageGenerator::new(ImagePixelFormat::Rgba8Unorm) {
        Ok(g) => g,
        Err(e) => {
            eprintln!("Skipping reuses_released_textures_within_a_frame: no Vulkan device ({e:#})");
            return;
        }
    };

    // 入力を読んで少し明るくして書き出す(前段の出力を入力に取る、チェーンの1ステップ)
    let source = r#"
        struct InputTextures { Texture2D<float4> tex0; };
        [vk::binding(0, 0)]
        ParameterBlock<InputTextures> inputs;
        struct EffectResources {
            [vk::image_format(APERIO_IMAGE_FORMAT)]
            RWTexture2D<float4> outputTex;
        };
        [vk::binding(0, 1)]
        ParameterBlock<EffectResources> res;

        [shader("compute")]
        [numthreads(16, 16, 1)]
        void main(uint3 gid : SV_DispatchThreadID) {
            uint w, h;
            res.outputTex.GetDimensions(w, h);
            if (gid.x >= w || gid.y >= h) {
                return;
            }
            let c = inputs.tex0.Load(int3(int2(gid.xy), 0));
            res.outputTex[gid.xy] = float4(c.rgb + 1.0 / 255.0, 1.0);
        }
    "#;
    let fill = r#"
        struct EffectResources {
            [vk::image_format(APERIO_IMAGE_FORMAT)]
            RWTexture2D<float4> outputTex;
        };
        [vk::binding(0, 1)]
        ParameterBlock<EffectResources> res;

        [shader("compute")]
        [numthreads(16, 16, 1)]
        void main(uint3 gid : SV_DispatchThreadID) {
            uint w, h;
            res.outputTex.GetDimensions(w, h);
            if (gid.x >= w || gid.y >= h) {
                return;
            }
            res.outputTex[gid.xy] = float4(0.0, 0.0, 0.0, 1.0);
        }
    "#;
    let compile = |name: &str, src: &str| {
        std::sync::Arc::new(
            CompiledShader::from_slang(name, src, "main", &generator, generator.image_format(), InputArity::Fixed, &[], &[], None)
                .expect("shader should compile"),
        )
    };
    let step = compile("texture_reuse_step", source);
    let fill = compile("texture_reuse_fill", fill);

    let (w, h) = (8u32, 8u32);
    let mut builder = ImageGenerateBuilder::new().add_shader(fill, None, w, h, true);
    for _ in 0..STEPS {
        builder = builder.add_shader(step.clone(), None, w, h, false);
    }

    let bytes = generator.generate_buf(builder).await.expect("pipeline execution should succeed");

    // 各ステップが前段に1ずつ足しているので、結果は STEPS
    for pixel in bytes.chunks_exact(4) {
        assert_eq!(pixel[0] as usize, STEPS, "chain result mismatch");
    }
    let count = generator.pooled_texture_count();
    assert!(
        count <= 3,
        "{} chained steps should reuse a few textures, but the pool holds {count}",
        STEPS + 1
    );
}
