// `no_inputs`を付けたステップが、直前までの出力を入力として受け取らない(入力0枚で実行される)ことを確認する。
// 並列ステップに付けた場合は、各ブランチが入力無しで始まること。

use aperio_gpu::compiled_func::{CompiledFunc, CpuOutput};
use aperio_gpu::image_generate_builder::ImageGenerateBuilder;
use aperio_gpu::image_generator::ImageGenerator;
use aperio_gpu::ImagePixelFormat;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;

/// 受け取った入力の枚数を `count` に記録して、2x2 の単色を出力するCPU関数
fn counting_func(count: Arc<AtomicUsize>) -> CompiledFunc {
    CompiledFunc::new(Box::new(move |inputs, _| {
        count.store(inputs.len(), Ordering::SeqCst);
        Ok(CpuOutput {
            data: [1.0, 0.0, 0.0, 1.0].repeat(4),
        })
    }))
}

fn source() -> ImageGenerateBuilder {
    let func = CompiledFunc::new(Box::new(|_, _| {
        Ok(CpuOutput {
            data: [0.0, 1.0, 0.0, 1.0].repeat(4),
        })
    }));
    ImageGenerateBuilder::new().add_func(func, None, 2, 2, false)
}

/// 入力の枚数の記録は「まだ呼ばれていない」と区別できるよう、初期値を大きくしておく
fn counter() -> Arc<AtomicUsize> {
    Arc::new(AtomicUsize::new(usize::MAX))
}

#[test]
fn steps_with_no_inputs_start_without_the_previous_output() {
    let rt = tokio::runtime::Runtime::new().expect("failed to build a tokio runtime");
    rt.block_on(run());
}

async fn run() {
    let generator = match ImageGenerator::new(ImagePixelFormat::Rgba8Unorm) {
        Ok(g) => g,
        Err(e) => {
            eprintln!("Skipping steps_with_no_inputs_start_without_the_previous_output: no Vulkan device ({e:#})");
            return;
        }
    };

    // 既定(no_inputs = false)では直前の出力を1枚受け取る
    let with_input = counter();
    let builder = source().add_func(counting_func(with_input.clone()), None, 2, 2, false);
    generator.generate_buf(builder).await.expect("pipeline should run");
    assert_eq!(with_input.load(Ordering::SeqCst), 1, "a normal step receives the previous output");

    // no_inputs = true なら入力0枚
    let without_input = counter();
    let builder = source().add_func(counting_func(without_input.clone()), None, 2, 2, true);
    generator.generate_buf(builder).await.expect("pipeline should run");
    assert_eq!(without_input.load(Ordering::SeqCst), 0, "a no_inputs step receives nothing");

    // 並列ステップに付けると、各ブランチが入力無しで始まる
    let branch = counter();
    let builder = source().add_parallel(
        vec![ImageGenerateBuilder::new().add_func(counting_func(branch.clone()), None, 2, 2, false)],
        true,
    );
    generator.generate_buf(builder).await.expect("pipeline should run");
    assert_eq!(branch.load(Ordering::SeqCst), 0, "branches of a no_inputs parallel start empty");

    // 付けない並列ステップのブランチは、直前の出力を受け取る
    let branch = counter();
    let builder = source().add_parallel(
        vec![ImageGenerateBuilder::new().add_func(counting_func(branch.clone()), None, 2, 2, false)],
        false,
    );
    generator.generate_buf(builder).await.expect("pipeline should run");
    assert_eq!(branch.load(Ordering::SeqCst), 1, "branches of a normal parallel receive the previous output");
}
