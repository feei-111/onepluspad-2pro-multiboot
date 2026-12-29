<!-- SPDX-License-Identifier: BSD-2-Clause-Patent -->
# OPD2413 多系统安装与实测记录

本分支基于 [原 macOS 项目 v1.0.1](https://github.com/yzddmr6/onepluspad-2pro-macos/releases/tag/v1.0.1)，保留上游的四种布局，并为 OPD2413 增加四种 Windows 布局。

## 使用预发布版安装 Windows

此版本面向 OPD2413 开发者。正式安装会清空 Android 用户数据和已有的其他系统。正式菜单经冷复位进入 Windows、DISM 部署和 Windows 桌面尚未完成实机验证。只查看分区预览时，请停在确认页。

公开的 `installer.img` 支持启动安装界面、查看布局和接收此 Fork 的更新。Windows 全新安装还需要绑定本机介质。公开镜像移除了构建机的局域网地址和介质清单。未绑定时，Windows 全新安装会在分区前停止。

从本仓库 [v1.0.1 预发布页面](https://github.com/feei-111/onepluspad-2pro-multiboot/releases/tag/v1.0.1) 下载同一版本的源码和全部七个发行附件。以下步骤使用 Linux 主机，在解压后的源码目录中执行。需要 Python 3.12 或更新版本、cpio、wimlib、Clang、LLVM、LLD、MinGW-w64 头文件、adb 和 fastboot。将七个附件放到源码目录外的 `../dist/v1.0.1/`。

准备以下本地输入。

- 将微软 Windows 11 ARM64 中文版 ISO 中的 `sources/boot.wim`、`sources/install.wim`、`efi/` 和 `boot/` 按原目录复制到 `../private/windows/`。安装器使用索引 1 的 ARM64 WinPE 和索引 3 的 Windows 11 专业版。其他索引不适用。
- 从 [WoA v3](https://github.com/zlj857857-alt/onepluspad-2pro-woa/releases/tag/v3-drivers-20261226) 下载 `Erhai-WoA-Drivers-Standard-1226-1942.zip` 放入 `../private/`。安装器内的 WoA UEFI 来自该项目的 20261223 通用版。
- 将 `MINGW_INCLUDE` 设为本机包含 `windows.h` 的 MinGW-w64 目录。将 `SERIAL` 设为平板的 fastboot 序列号。

```bash
dist=../dist/v1.0.1
private=../private
mkdir -p "$private/media"
(cd "$dist" && sha256sum -c PREBUILT-SHA256SUMS)
tools/woa/build-probe "$private/pe" "$MINGW_INCLUDE" bind
python3 -B tools/woa/make-deploy.py "$private/windows" "$private/Erhai-WoA-Drivers-Standard-1226-1942.zip" "$private/pe/bind.exe" "$private/media/pe"
bash tools/woa/pack-windows "$private/windows/sources/install.wim" "$private/media"
```

仅 Android + Ubuntu + Windows 需要在绑定前另行执行 `bash tools/woa/make-ubuntu /path/to/ubuntu-pad2pro-v1.0.2-rootfs.squashfs "$private"`。此步骤使用 [Ubuntu v1.0.2](https://github.com/yzddmr6/onepluspad-2pro-mainline/releases/tag/v1.0.2) 合并后的 SquashFS，需安装 unsquashfs 和 aarch64-linux-gnu-gcc。

下一步会在电脑上生成新的 `../private/release/`，其中的镜像绑定了自己的文件清单。使用这个镜像和同一目录下的配套文件。将已解锁的平板置于 bootloader fastboot 并保持 USB 直连。

```bash
python3 -B tools/woa/repack.py "$dist" --bind "$private"
fastboot -s "$SERIAL" boot "$private/release/installer.img"
python3 -B tools/woa/serve.py "$private" --serial "$SERIAL"
```

等电脑显示 `USB media ready`，再在平板选择布局。安装器只需临时引导，不能把它直接刷入 boot。不要上传个人生成的介质或绑定后的镜像。

## 安装时会发生什么

1. 电脑用 `fastboot boot` 临时启动改版安装器。电脑端 `tools/woa/serve.py --serial` 校验媒体后等待平板请求，触屏仍由平板控制。Windows 介质经直连 USB 数据线传输，无需 U 盘和扩展坞。macOS 组装沿用上游的联网下载流程。
2. 在「全新安装」选择布局、地区和容量。包含 macOS 时按原流程设置管理员。确认页按 GiB 向下取整。长按确认前不会重新分区。
3. 安装器核对当前 GPT、固件、安装环境以及介质清单。正式全新安装改写 GPT 尾部、格式化 ESP、擦除 userdata 和 metadata，并重建 macos_nvram。保留 Android 系统固件和当前 init_boot_a、vendor_boot_a。T200 的 userdata 位置与原来相同，用户数据仍会清空。
4. 安装器组装 macOS 或写入 Ubuntu，格式化 NTFS 系统卷及恢复卷。每 8 MiB 核对一次传输内容。Linux 下的 wimlib 只负责把原始 install.wim 搬到 Windows 卷，随后用 ntfscat 回读全部字节，比较 SHA-256。这样避免了直接从 Linux 展开 Windows 时丢失扩展属性的问题。
5. 安装器把部署版 ARM64 WinPE 放入内置共享 ESP，写入磁盘和三个目标分区的 GUID、类型、位置与容量，写入菜单和正式组合 boot_a，设置一次性 Windows 请求。此时平板界面只报告已写入系统镜像。
6. 重启后 Stage 0 清除请求并进入 WoA UEFI。WinPE 的 bind.exe 检查实际磁盘及分区记录，将 ESP、Windows 和 WinRE 临时映射为 S、W、R。匹配失败会停在命令窗口。不会用磁盘 0 或固定分区号作为安装目标。
7. WinPE 调用 DISM 应用微软 ARM64 专业版索引 3，保留扩展属性，接着向离线系统注入 WoA v3 的 21 套驱动包。复制 WinRE 并设置恢复镜像路径，运行 BCDBoot 和 BCDEdit。引导校验通过后移除临时 WIM 和部署标记，重新启动。未加入强制安装未签名驱动、修改证书信任或关闭安全检查的命令。
8. 后续重启在菜单继续选择 Windows，直至完成微软首次开机设置。T200 默认仍是 macOS，菜单超时 5 秒。WoA 固件能否自动进入微软引导、驱动能否全部加载以及 WinRE 最终是否启用，还需真机确认。

## T200 分区

OPD2413，512 GB，16 GB 内存，4096 字节逻辑扇区。第 1 至 14 项边界不变，metadata 位于第 10 项。

| GPT | 名称 | 起始 LBA | 末尾 LBA | 容量 |
|---|---|---:|---:|---:|
| 15 | userdata | 3617586 | 56046385 | 200 GiB |
| 16 | macos_esp | 56047616 | 56440831 | 1.5 GiB |
| 17 | macos_nvram | 56440832 | 56442879 | 8 MiB |
| 18 | win_msr | 56442880 | 56446975 | 16 MiB |
| 19 | windows | 56446976 | 90001407 | 128 GiB |
| 20 | winre | 90001408 | 90394623 | 1.5 GiB |
| 21 | macos | 90394624 | 124196858 | 128.945 GiB |

原 1 GiB ESP 无法同时容纳部署版 WinPE、引导文件和安装环境。调整后 ESP 与 WinRE 合计仍为 3 GiB。Windows 单系统保留 16 GiB 最小 userdata，不展示 Android。Android + Windows 及 Android + Ubuntu + Windows 将末尾可分配空间给 Windows。原有四种方案沿用原逻辑，包括原有 Ubuntu 预留方式。新增含 Ubuntu 和 Windows 的方案使用已校验的 Ubuntu v1.0.2 根文件系统及 /boot/erhai 启动文件，尚未验证真机启动及传感器。

## 日常更新

「检查新版本」默认读取 `feei-111/onepluspad-2pro-multiboot` 的 GitHub Releases。安装器、校验清单和 macOS 移植组件使用这个仓库的版本附件。上游只用于开发时同步代码。没有符合条件的新版本时继续使用当前版本。平板会校验安装器摘要、版本和多系统标记，校验失败时保留原有菜单入口。

发布标签使用 `v主版本.次版本.修订号`。发布附件为 `installer.img`、`PREBUILT-SHA256SUMS`、`prebuilt-manifest.json` 以及四个 `erhai-prebuilt-*.tar.zst`。发布前应使用对应版本构建、验证兼容性。当前私有测试包包含本地介质地址和清单。不要直接上传私有目录、Windows 介质和用户配置。

T200 初装时，电脑端介质服务提供与安装器匹配的安装环境和四个预编译包，平板在分区前按内置清单校验。原先的 Apple 系统文件下载方式保持不变。此处的局域网地址只用于指定的本地介质服务。

保留数据更新 macOS 时使用已有系统盘，按上游事务更新系统组件和受管的 EFI 文件。重装 macOS 时保留微软目录、ARM64 默认引导和已有分区。原版电脑安装包仍只用于旧四种布局，不能拿旧的 258.96 GiB 系统盘覆盖 T200。

## 维护者从上游基础镜像打包

以下命令从仓库根目录执行。输入包括原 macOS 项目 v1.0.1 的七个发行附件、编译好的 ARM64 界面和双固件启动组件、解出的微软 ISO、原版 WoA 驱动压缩包、Ubuntu SquashFS、arm64.sha256 所列 Ubuntu 包及主机 QEMU。私有介质不随源码分发。

```bash
work=../multiboot-work
private="$work/private"
export PATH="$PWD/$work/pkg/usr/bin:$PATH"
export LD_LIBRARY_PATH="$PWD/$work/pkg/usr/lib"
mkdir -p "$private/media"
tools/woa/build-probe "$private/pe" "$work/pkg/usr/x86_64-w64-mingw32/include" bind
python3 -B tools/woa/make-deploy.py "$private/windows" ../woa-review/Erhai-WoA-Drivers-Standard-1226-1942.zip "$private/pe/bind.exe" "$private/media/pe"
bash tools/woa/pack-windows "$private/windows/sources/install.wim" "$private/media"
bash tools/woa/make-ubuntu ../inputs/ubuntu/ubuntu-pad2pro-v1.0.2-rootfs.squashfs "$private"
python3 -B tools/woa/package.py "$work" --base "http://${MEDIA_HOST}:18213"
python3 -B tools/woa/repack.py "$private/release" --public "$work/dist/v1.0.1"
```

`MEDIA_HOST` 是备用局域网服务地址，直连 USB 时不使用该地址。平板已通过 fastboot 临时启动改版安装器后，电脑可用 `python3 -B tools/woa/serve.py ../multiboot-work/private --serial "$SERIAL"` 提供介质。不要同时启动旧版电脑安装程序。普通全新安装前保持直连至自动重启。此命令本身不分区。探测用的 ram-test 镜像只能用于临时引导。

## 已验证的范围

- 原版 WoA 和临时 Stage 0 直达分支均能由内置 ESP 启动只读探测版 WinPE，识别原有双系统 GPT。
- 电脑测试包含 256/512 GB 的八个布局、四种新布局的模拟安装、T200 的模拟更新和重装、USB 伪终端完整传输以及 128 GiB NTFS 文件读回。
- 真机临时安装器显示原有双系统和八个安装选项。四种新增布局介质预检都通过。T200 的部署文件共 8,584,665,668 字节，经 USB 全量接收并校验用时 53 秒，另核验了 96 MiB 安装器。实际写入和回读只在 RAM 内的 128 MiB 测试文件进行。
- 未执行永久安装。正式菜单发出的 SDAM2 请求、重启回环、微软 DISM 部署、驱动签名与加载、首次开机以及装完后的三系统切换均待实测。
