# renderqa

Engine-agnostic render acceptance & regression checker for AI-generated videos.
AI 生成视频的「验收 / 自证层」：引擎无关（Remotion / HyperFrames / raea / Concat / 纯 ffmpeg 均可），只看产物，不看内核。

## Why

Coding agent 渲染成功的标志是「退出码 0」，但画面正确性是另一回事：黑帧、冻结、音画偏移、爆音、
元素出界都不会报错。各家引擎自带的 check 互不相通、且只验渲染前的静态配置。renderqa 站在所有引擎
的上游，对**渲染产物本身**做验收，并把每次验收结果存成可追溯的 finding 账本，回答两个问题：

1. 这一版过没过？（`check`）
2. 改了一版之后，修好了什么、有没有弄坏别处？（`diff`）

## Features (v0.1)

- **零依赖**：纯 Python 标准库，只需要机器上有 `ffmpeg` / `ffprobe`
- **纯信号检测，零模型成本**：
  - 黑帧检测（`blackdetect`）
  - 冻结帧检测（`freezedetect`）
  - 音频缺失 / 音画时长漂移（video 流与 audio 流时长差，双时钟对比的 MVP 形态）
  - 响度上限（`volumedetect`，对照 spec 阈值）
  - 总时长与预期偏差
- **设计意图检查（spec 显式开启，超越技术参数）**：
  - 安全区越界：spec 声明上下左右边距，边距内检出高亮内容 → `safe_area_violation`
  - 字幕阅读时长：spec 声明字幕 cue，字符数 ÷ 显示时长低于最低阅读速度 → `subtitle_reading_speed`
  - 低对比：帧内亮度动态范围（`signalstats` YMAX−YMIN）低于下限且持续 → `low_contrast`
- **镜头映射**：spec 里按时间划分 shots，每条 finding 自动归到所属镜头
- **结构化 finding 账本**：稳定 ID（type + shot + 时间码桶），可 diff、可入 CI
- **抽帧落盘**：`--frames-dir` 导出均匀抽帧（给后续 VLM 抽查 / 人审用的钩子）
- **VLM 抽查（可选，BYOK）**：`--vlm` 把抽出的帧交给 OpenAI 兼容视觉模型，产出设计意图层 finding
  （元素遮挡 / 文字裁切 / 低对比 / 构图越界）；默认关闭、零成本路径不受影响，VLM 不可用时降级为 warning 不阻塞
- **回归对比**：`renderqa diff` 输出新增 / 已修复 / 未变化三类 findings

## Install

```bash
git clone https://github.com/arixse/renderqa.git
cd renderqa
pip install -e .
```

要求：Python ≥ 3.10，PATH 里有 `ffmpeg` 与 `ffprobe`（Windows 推荐 gyan.dev full build）。

## Usage

### 1. 写一份 spec（声明「正确」长什么样）

`examples/spec.example.json`:

```json
{
  "version": 1,
  "fps": 30,
  "expected_duration_s": 10.0,
  "audio": { "required": true },
  "loudness": { "max_mean_volume_db": -16 },
  "black": { "enabled": true, "min_duration_s": 0.1 },
  "freeze": { "enabled": true, "min_duration_s": 1.0 },
  "shots": [
    { "id": "shot-01", "start_s": 0.0, "end_s": 3.0, "note": "开场标题" },
    { "id": "shot-02", "start_s": 3.0, "end_s": 10.0, "note": "主体内容" }
  ]
}
```

字段含义见 `docs/SPEC_SCHEMA.md`。

### 2. 验收

```bash
renderqa check output.mp4 --spec spec.json
renderqa check output.mp4 --spec spec.json --out findings.json --frames-dir frames/
```

输出人类可读摘要 + 结构化 findings；存在 error 级 finding 时退出码为 1，可直接进 CI：

```bash
renderqa check out.mp4 --spec spec.json --out findings.json || exit 1
```

每次 check 会自动把结果追加到项目目录的 `.renderqa/ledger/`（带时间戳与 spec 版本
元信息），后续 `renderqa diff` / `renderqa history` 直接可用，无需手动 `--out`。
不想留痕时加 `--no-ledger`；用 `--ledger-dir` 可改账本位置。

### 3. 回归对比

```bash
renderqa diff findings.v1.json findings.v2.json
```

新增的 error 级 finding 会让退出码为 1。

不传路径时，`diff` 默认对比账本里最近两次 check：

```bash
renderqa check v1.mp4 --spec spec.json
renderqa check v2.mp4 --spec spec.json
renderqa diff                                    # 最近两版，新增 error 时退出码为 1
renderqa diff --against 2                        # 最新版 vs 两轮之前
renderqa diff --against 20270102T030619Z-check.json   # 指定历史条目（前缀匹配即可）
```

### 3.5 查询历史账本

```bash
renderqa history                                 # 列出全部账本条目（时间戳 / video / spec 版本 / e-w-i 计数）
renderqa history --type black_frames             # 只看某类 finding
renderqa history --shot shot-02                  # 只看某个镜头的 finding
renderqa history --video out.mp4 --limit 10      # 只看某条视频、最近 10 次
```

### 4. VLM 抽查（可选）

把抽出的帧交给视觉模型做设计意图层检查（元素遮挡、文字裁切、低对比、构图越界）。
自带 API Key（BYOK），Key 只走环境变量，不出现在命令行：

```bash
export RENDERQA_VLM_API_KEY="sk-..."            # 必填
export RENDERQA_VLM_BASE_URL="https://api.openai.com/v1"   # 可选，兼容 OpenAI 接口即可
export RENDERQA_VLM_MODEL="gpt-4o-mini"          # 可选

renderqa check output.mp4 --spec spec.json --vlm
# 也可用 --vlm-base-url / --vlm-model 覆盖环境变量
```

行为约定：

- `--vlm` 不传时完全不联网，零成本路径不受影响
- VLM finding 与纯信号 finding 同 schema、同账本、可一起 `diff`；类型带 `vlm_` 前缀
  （`vlm_element_occlusion` / `vlm_text_cropped` / `vlm_low_contrast` / `vlm_composition_violation`）
- 每次最多抽查约 12 帧（均匀采样），控制成本
- 失败降级：Key 缺失 / 接口不通 / 返回异常 → 记一条 `vlm_unavailable` warning，
  不阻塞 check，退出码逻辑与纯信号路径一致

### 5. 端到端 demo：两个引擎，同一份 spec

Remotion 与 HyperFrames 官方示例工程各渲染一支成片，用同一份 spec
（`examples/demo-spec.json`）验收，实测数字见 [`docs/DEMOS.md`](docs/DEMOS.md)：

| 引擎 | 版本 | 成片实测 | renderqa 结果 |
| --- | --- | --- | --- |
| Remotion | 4.0.553（blank 模板） | 1280x720@30fps，2.0s，无音频 | 1 error（black_frames 1.97s）+ 1 info |
| HyperFrames | 0.10.86（blank 模板） | 1920x1080@30fps，10.0s，无音频 | 1 error（black_frames 9.97s）+ 1 info |

同一套 finding schema、同一个判定口径，两个引擎产物进同一种账本，且可跨引擎 `diff`。

## Findings JSON

```json
{
  "video": "out.mp4",
  "spec": "spec.json",
  "findings": [
    {
      "id": "a1b2c3d4",
      "type": "black_frames",
      "severity": "error",
      "shot": "shot-01",
      "start_s": 0.0,
      "end_s": 0.8,
      "message": "black segment 0.80s (threshold 0.10s)",
      "evidence": { "black_duration": 0.8 }
    }
  ],
  "summary": { "error": 1, "warning": 2, "info": 0 }
}
```

ID = sha1(type | shot | 时间码按 0.1s 取整) 前 8 位：同一问题跨版本位置微移时保持稳定，
`diff` 不会因抖动误报。

### Ledger 条目（`.renderqa/ledger/`）

`check` 自动写入的账本条目在外层带 schema 与元信息，`report` 字段即上面的 findings JSON：

```json
{
  "schema": "renderqa/ledger@1",
  "meta": {
    "timestamp": "2027-01-02T03:06:19Z",
    "renderqa_version": "0.2.0",
    "spec": "spec.json",
    "spec_version": 1,
    "video": "out.mp4"
  },
  "report": { "video": "out.mp4", "findings": [ ... ], "summary": { ... } }
}
```

`.gitignore` 建议加入 `.renderqa/`（按团队习惯决定是否入库）。

## Roadmap

- [x] VLM 抽查 worker（BYOK，OpenAI 兼容接口）：抽帧 → 结构化 finding（遮挡 / 文字裁切 / 对比度 / 构图）
- [x] 安全区越界 / 字幕阅读时长等设计意图检查
- [x] finding 账本按项目持久化（`.renderqa/` 目录）
- [x] HyperFrames / Remotion 官方示例工程端到端 demo
- [ ] finding schema RFC（目标：跨引擎通用验收口径）

## License

MIT
