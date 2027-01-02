# 端到端 demo：同一份 spec 验收两个引擎的成片

renderqa 的核心主张是**引擎无关**：只看产物，不看内核。本文用两个官方示例工程
（Remotion、HyperFrames）从零渲染成片，再用**同一份 spec** 走 `renderqa check`，
所有数字均为 2027-01-02 实测。

两个 demo 的完整命令均可复制复现，环境要求一致：Python ≥ 3.10、Node ≥ 22、
PATH 里有 ffmpeg / ffprobe，外加 renderqa 本体（`pip install -e .`）。

## 共享 spec

两个 demo 共用 `examples/demo-spec.json`（声明 fps 30、音频可选、黑帧/冻结检测开启、
两个镜头区间；不约束总时长，因为两个官方模板的默认时长不同）：

```json
{
  "version": 1,
  "fps": 30,
  "audio": { "required": false },
  "black": { "enabled": true, "min_duration_s": 0.1 },
  "freeze": { "enabled": true, "min_duration_s": 1.0 },
  "shots": [
    { "id": "shot-01", "start_s": 0.0, "end_s": 5.0, "note": "前半" },
    { "id": "shot-02", "start_s": 5.0, "end_s": 15.0, "note": "后半" }
  ]
}
```

> 在 git 仓库目录里执行 `create-video` 会报错，demo 工程请建在仓库外（如 `~/demos/`）。

## Demo 1：Remotion 官方 blank 模板

实测版本：`create-video@latest`（@remotion/cli 4.0.553）。

```bash
npx create-video@latest --yes --blank remotion-demo
cd remotion-demo
npx remotion render src/index.ts MyComp out/remotion-demo.mp4
cd ..
renderqa check remotion-demo/out/remotion-demo.mp4 --spec examples/demo-spec.json
```

实测成片参数与 renderqa 结果：

| 项目 | 实测值 |
| --- | --- |
| 分辨率 / 帧率 | 1280x720 @ 30 fps，60 帧 |
| 总时长 | 2.000 s |
| 音频流 | 无（spec 声明可选 → info，不 fail） |
| 文件大小 | 5.4 KB |
| findings | **1 error**：`black_frames[shot-01] @ 0.00s-1.97s`（black segment 1.97s）+ 1 info：`audio_missing` |
| 退出码 | 1（有 error 级 finding） |

## Demo 2：HyperFrames 官方 blank 模板

实测版本：hyperframes 0.10.86（HeyGen 开源，npm 包 `hyperframes`，Node ≥ 22）。

```bash
npx --yes hyperframes@0.10.86 init hyperframes-demo
cd hyperframes-demo
npx --yes hyperframes@0.10.86 render -o out/hyperframes-demo.mp4
cd ..
renderqa check hyperframes-demo/out/hyperframes-demo.mp4 --spec examples/demo-spec.json
```

实测成片参数与 renderqa 结果（render 21.5s，GPU 截帧）：

| 项目 | 实测值 |
| --- | --- |
| 分辨率 / 帧率 | 1920x1080 @ 30 fps，300 帧 |
| 总时长 | 10.000 s |
| 音频流 | 无（spec 声明可选 → info，不 fail） |
| 文件大小 | 27.6 KB |
| findings | **1 error**：`black_frames[shot-01] @ 0.00s-9.97s`（black segment 9.97s）+ 1 info：`audio_missing` |
| 退出码 | 1（有 error 级 finding） |

## 结果解读：为什么两个 demo 都命中 black_frames？

两个官方 blank 模板本身就是「黑底 + 少量占位文字」（Remotion 的组件返回 null，
HyperFrames 的 GSAP 时间线为空、黑底白字标题）。renderqa 的 `blackdetect` 口径是
「黑像素占比 ≥ 98% 的片段」，占位文字面积极小，所以两支成片都被如实判为黑帧。

这不是误报，而是**引擎无关性的直接证明**：

- 同一份 spec、同一套 finding schema，两个引擎的产物进入**同一种判定口径**；
- 换引擎不影响验收结论的结构——renderqa 不知道也不关心成片出自谁手；
- 两份 findings JSON 可直接互相 `renderqa diff`（跨引擎回归对比）：

```bash
renderqa check remotion-demo/out/remotion-demo.mp4 --spec examples/demo-spec.json --out remotion.json
renderqa check hyperframes-demo/out/hyperframes-demo.mp4 --spec examples/demo-spec.json --out hyperframes.json
renderqa diff remotion.json hyperframes.json
```

实测 diff 输出（黑帧时长桶不同 → 稳定 ID 不同 → 旧问题 resolved、新问题 new）：

```
regression diff: remotion.json -> hyperframes.json
  new findings:       1
  resolved findings:  1
  unchanged findings: 1
NEW:
  ERROR   black_frames[shot-01]: black segment 9.97s (threshold 0.10s)
RESOLVED:
  ERROR   black_frames[shot-01]: black segment 1.97s (threshold 0.10s)
```

把官方模板里的占位内容换成真实画面后，black_frames 自然消除——这正是
「先渲染、后验收」闭环的第一步。
