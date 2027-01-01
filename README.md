# ENCODING-BOT

基于 Python（Pyrofork）和 FFmpeg 的 Telegram 视频压缩 / 编码机器人。

## 功能

- **视频编码**：输出格式 MKV / MP4 / AVI；编码器 H.264 / H.265(HEVC)；支持自定义 CRF、预设、分辨率、帧率、10-bit，以及音频编码、码率、采样率、声道设置。
- **音轨重排**（`/af`）：通过内联按钮交互式调整视频的音轨顺序、设置默认音轨。
- **下载方式**：Telegram 文件（`/dl`）、直链（`/ddl`）、批量（`/batch`）、常见网盘直链解析；压缩包自动解压后处理。
- **队列管理**：任务排队执行，`/queue` 查看、`/clear` 清空。
- **水印与字幕**：静态 / 动态水印（可调透明度）、硬字幕 / 软字幕复制、元数据写入。
- **个人设置**：每个用户独立的编码参数，互不影响，`/reset` 一键恢复默认。

## 命令

| 命令 | 说明 | 权限 |
| :--- | :--- | :--- |
| `/start` `/help` | 启动 / 帮助 | 所有用户 |
| `/dl` | 回复视频或文档进行编码 | 所有用户 |
| `/af` | 音轨重排（回复视频） | 所有用户 |
| `/ddl [url] [文件名]` | 下载直链并编码 | 所有用户 |
| `/batch [url]` | 批量处理 | 所有用户 |
| `/settings` | 打开个人编码设置 | 所有用户 |
| `/reset` | 重置个人设置 | 所有用户 |
| `/vset` | 查看当前设置 | 所有用户 |
| `/queue` `/clear` | 查看 / 清空任务队列 | 所有用户 / Owner |
| `/stats` `/status` | 统计、系统状态 | 所有用户 |

## 配置

通过项目目录下的 `.env` 文件配置（参考 `.env` 中的注释，`load_dotenv()` 自动加载）：

| 变量 | 说明 |
| :--- | :--- |
| `API_ID` `API_HASH` | Telegram API 凭据（my.telegram.org） |
| `BOT_TOKEN` | BotFather 获取的机器人令牌 |
| `DATABASE_PATH` | SQLite 数据库文件路径（默认 `bot.db`） |
| `OWNER_ID` | 所有者用户 ID（空格分隔可多值） |
| `ALLOW_OTHERS` | 是否允许非 Owner 用户使用（`true`/`false`，默认 `false` 仅 Owner） |

> 下载 / 编码目录固定使用系统临时目录（`/tmp/ENCODING-BOT/`）；日志输出到终端；下载停滞检测与重试使用内置最佳参数。

## 部署

### 本地运行

需要 **Python 3.13+** 和 **FFmpeg 6.x**（需编译支持 `libx265`、`libx264`、`libopus`）。

```bash
pip3 install .
python3 -m VideoEncoder
```

开发环境：

```bash
pip3 install -e ".[dev]"
pytest
```

### 运行（`./run.sh`）

在项目目录直接运行，使用 `systemd-run` 创建**临时** unit（不安装任何服务文件，进程退出后自动清理）：

```bash
./run.sh          # 启动（自动创建 .venv 并安装依赖）
./run.sh logs     # 跟随日志（journalctl -u encoding-bot -f）
./run.sh stop     # 停止
```

- 需要 root 或 `sudo`（`systemd-run` 创建 transient system unit）；非 root 时脚本自动 `sudo` 提权。
- 凭据从项目目录 `.env` 读取；数据库默认写入项目目录 `bot.db`。

## 默认压缩参数

新用户默认采用激进压缩配置（`/settings` 可逐项调整，`/reset` 恢复默认）：

| 项 | 默认 | 说明 |
| :--- | :--- | :--- |
| 编码器 | H.265 (x265) | 压缩率比 H.264 高约 30-50% |
| 位深 | 8-bit (Main) | 兼容性最佳；10-bit 可在 `/settings` 中开启 |
| CRF | 28 | 数值越大压缩越狠（面板范围 18-30） |
| 预设 | medium | 压缩/速度平衡（可选 ultrafast → veryslow 全档） |
| 分辨率 | 480p（短边） | 源小于 480p 时不放大 |
| 音频 | Opus 96k | 比 AAC 压缩率更高 |
| 容器 | MP4 | `+faststart` 边下边播；HEVC 带 `hvc1` tag |
| 缩放 | Lanczos | 高质量缩放算法 |

## 注意

- 每个用户同时只能有一个编码任务，避免资源耗尽。
- 用户设置相互隔离，任何人无法覆盖他人配置。
- 编码前会探测输入音轨：ffmpeg 无法解码的轨道（如 QuickTime `apac`）会被跳过；全部音轨都不可解码时输出纯视频，而不是让整次编码失败。
