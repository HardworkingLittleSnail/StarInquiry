# V5.7 Windows 安装与恢复

## 快速启动

关闭旧后台，解压到可写短路径，双击 `start.bat`。Python 3.12 x64 已存在时复用；缺失时可同意通过官方 Windows Package Manager 安装，若 winget 无法使用则需要手动安装 Python。向导随后在默认浏览器打开，仅本机可访问。选择计算环境、生成模型及可选组件，点击开始安装。完成后点击进入系统。以后直接双击 start.bat。升级补丁覆盖源文件即可，保留 data、models、runtime、.venv312。请先备份旧目录，避免在运行时覆盖。

## 模型与硬件预算

以下为 Windows 4096 上下文、单任务的部署规划估算，并非模型厂商保证。GPU 仍需系统 RAM；CUDA 建议独立显存满足该档，Vulkan 显存未知时靠实际设备和加载测试。CPU 模型速度取决于 CPU 和内存带宽。磁盘为新安装预留建议（不含大型自建资料），GPU 建议额外预留约 3 GiB。

| 模型 | 权重大小（十进制 GB） | 最低系统 RAM 建议 | GPU VRAM 建议 | 磁盘预留建议（CPU） |
|---|---:|---:|---:|---:|
| Qwen3-1.7B Q4_K_M | 1.28 | 8 GiB | 3 GiB | 5 GiB |
| Qwen3-4B-Instruct-2507 Q4_K_M | 2.50 | 8 GiB | 5 GiB | 7 GiB |
| Qwen3-4B-Instruct-2507 Q5_K_M | 2.89 | 12 GiB | 6 GiB | 8 GiB |
| Qwen3-8B Q4_K_M | 5.03 | 16 GiB | 8 GiB | 11 GiB |

16GB 无 GPU 优先复用原 4B 模型；可选 8B 但速度必须实测。安装成功判断为真实 `/health` + `/v1/chat/completions` 有正文返回；GPU 还要求有层卸载证据。

## 依赖

Python 3.12 x64；`requirements.txt` 与 `requirements-semantic.txt` 写明兼容版本范围，自动解析可用 wheel，`pip check` 与实际导入检查；安装后锁定实际版本记录至 `data/installed-dependencies.txt`。推理运行时独立于 Python：新安装优先使用固定已核对哈希的 llama.cpp b13264 官方 Windows CPU / CUDA 12.4 / Vulkan 包。兼容且通过试推理的旧 CPU 运行时可复用。CUDA DLL 由官方 release 安装，不要求整个 CUDA Toolkit 或 PyTorch；建议 NVIDIA Windows 驱动 551.61 以上，较早兼容驱动需实测。Vulkan 需要显卡厂商兼容驱动。VC++ 2015–2022 x64 运行库缺失且用户同意时，尝试官方 Microsoft winget 包，可能需要 UAC 确认。不会自动更新或卸载显卡驱动。

## 异常恢复

| 故障 | 处理 |
|---|---|
| Python venv pip 损坏 | ensurepip 修复；无法修复则隔离旧环境重建 |
| pip 版本冲突 / 下载失败 | 兼容范围解析、已装包复用、离线 wheelhouse、配置网络路径及多镜像、损坏 wheel 无缓存重试、导入与 pip check |
| 模型文件名与元数据错误 | 4 个已核对的文件名、精确大小及 SHA256；生成模型不依赖远端 metadata API |
| 模型连接中断 / 403/404/429/5xx / DNS / TLS | 有界重试、多路径；Range 续传；服务器忽略 Range 时安全重下；不关闭 TLS |
| 文件损坏 | 哈希核验、隔离旧损坏文件、清理不匹配的临时数据 |
| GPU 显存或设备不兼容 | 全层卸载失败尝试 16、8 层；经明确许可 CUDA→Vulkan→CPU；不偷偷改变模型 |
| 旧 CPU 运行时不兼容 | 试推理失败时尝试固定版本运行时 |
| 可选 BGE/重排安装失败 | 独立记录故障，保留生成及可用检索功能；以后 setup.bat 修复 |
| 磁盘不足/权限/驱动缺失 | 阻止无效安装，保留已下载的有效数据；清理空间、重新检测或手动处理后重试 |

`setup.bat` 重开向导，也可用于更换计算环境及生成模型。已有完整权重与哈希匹配时不会重复下载。手动下载模型的官方文件名见 `scripts/setup_profiles.py`，原名放在 models/ 后运行向导。官方运行时 ZIP 可放在 runtime/ 后由向导核验解压。旧版 `repair-generator.bat` 仅修复 4B Q4，其他档应使用向导。`prepare-offline.bat` 为旧版 CPU 4B 离线准备入口；其他档请先用向导联网安装选定环境，另准备 `wheelhouse-py312` 并复制验证过的模型、运行时与配置。不可在完全断网且缺少有效缓存时下载缺失组件。`STAR_KEEP_PROXY=1` 可禁止绕过企业代理。

日志：`data/wizard-install.log`、`data/wizard-status.json`、`data/setup-inference.log`、`data/setup-dependencies.log`、`data/setup-models.log`、`data/llama.log`。已验证配置 `data/install-profile.json` 保存实际后端、GPU 层数、模型文件与运行时。请勿公开代理密码或 token。遇到真正无法修复的异常，保留日志并重试；不要关防火墙、杀毒或证书校验。

## 上游核对来源

- https://huggingface.co/bartowski/Qwen_Qwen3-1.7B-GGUF/tree/main
- https://huggingface.co/bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF/tree/main
- https://huggingface.co/bartowski/Qwen_Qwen3-8B-GGUF/tree/main
- https://github.com/ggml-org/llama.cpp/releases/tag/b13264
- https://github.com/ggml-org/llama.cpp/attestations/80983218
- https://docs.nvidia.com/cuda/archive/12.4.0/cuda-toolkit-release-notes/index.html
