<!-- SPDX-License-Identifier: BSD-2-Clause-Patent -->
# OPD2413 多系统安装与实测记录

`main` 在[上游 macOS 正式版](https://github.com/yzddmr6/onepluspad-2pro-macos/releases/latest)的四种布局之上，为 OPD2413 增加四种 Windows 布局。开发分支与已发布附件可能不同，安装时请使用同一发行标签的源码和附件。

## 当前源码与已发布版本

v1.4.1 采用 20261231 版 WoA UEFI 原始载荷。Windows 布局在全新安装、断点恢复、重装 macOS 和系统更新时检查共享 ESP 的 `fw/gen80000_zap.mbn`，缺失或内容不符时写入已验证的 WoA v3 文件。保留其他固件。原生 UEFI 负责初始化 Adreno 830 并声明设备。已发布的 v1.1.0 附件仍沿用旧版引导。

首次安装和重装 Windows 均使用 [WoA v1.4.1](https://github.com/feei-111/onepluspad-2pro-woa/releases/tag/v1.4.1) 的 21 套驱动。显卡 .225 内核驱动从 [PR #13 的 2f60511](https://github.com/tianxiunb666-lgtm/onepluspad-2pro-woa/tree/2f60511286121353ce15c6e354ff390b52c18c3f) 编译，配套 R15 的 ARM64 用户态 DLL 和含三项固件复制规则的 INF。触控 .209 保留完整诊断。其余 19 套驱动保持上游 v3 版本。

**确认安装前请留意证书提示。** WinRE 将 T200 Local Driver Test 测试证书加入新 Windows 的本机受信任根和受信任发布者。系统也会信任该证书签署的其他代码。证书 SHA-256 为 `22e9a5d176b6e40bf427198baf5bc6393e9fb5dbc21f82d527fffd16fb777eff`。这两套驱动未经微软认证，安装器不启用测试模式。修复引导、单独更新驱动、更新安装环境或 macOS 均不导入此证书。

[T200 配件 v4.2](https://github.com/feei-111/onepluspad-2pro-woa/blob/v1.4.1/T200Pad/README.md) 以 ARM64 为编译目标，安装在 `C:\Program Files\T200Pad`，登录后自动启动。初次使用手写笔时，打开托盘面板，点击「启用笔型切换」。不要同时启动独立的手写笔或触控板桥接程序。

**Windows 电源设置。** 使用 v1.4.1 安装环境初装或重装 Windows 时，WinRE 会在首次启动前将新系统默认控制集的 `Control\Power\HibernateEnabled` 设为 `0` 并回读核对，关闭磁盘休眠和依赖它的快速启动。显卡按驱动默认方式加载。修复引导和更新驱动保留原有电源设置。

v1.4.0 安装环境没有这一步。已安装的系统可在管理员终端执行 `powercfg /hibernate off`，无需重装。用 `powercfg /a` 查看可用的睡眠状态，用 `powercfg /hibernate on` 重新启用休眠。

已有 Windows 可从 [WoA v1.4.1](https://github.com/feei-111/onepluspad-2pro-woa/releases/tag/v1.4.1) 下载 `T200-Tools-v4.2-Windows-ARM64.zip`。退出托盘程序后，将 `T200Pad.exe` 和 `Optional\T200Power.exe` 复制到 `C:\Program Files\T200Pad\` 并启动 `T200Pad.exe`。仅更新安装环境、macOS 或驱动不会替换已有 Windows 中的工具。

## v1.4.1 平板在线安装

从[多系统正式版](https://github.com/feei-111/onepluspad-2pro-multiboot/releases/tag/v1.4.1) 下载 `installer.img`。首次从电脑运行 `fastboot boot installer.img`，待平板出现触控界面即可拔线。已有新版安装环境时从启动菜单选择「安装与更新」。

- **全新安装**会清空现有用户数据。选择包含 Windows 的布局、容量并联网。安装器从优启通的公开 Metalink 目录动态取得短期链接，仅接受微软 CDN 上指定的简体中文 Windows 11 ARM64 26300.9457。分区前检查来源、启动文件、标准驱动及其哈希。Windows 使用专业版索引 3，语言和版本固定，macOS 地区选项只管 macOS。
- **断点续传**按 64 MiB 校验目标 Windows 分区上的安装映像，重新选择相同布局和容量，或再次选择相同的独立重装任务。已有未完成任务请先用原版本完成，驱动包摘要改变时无法跨版本续传。保留连续通过校验的部分，重取首个错误块及后续数据，最后回读完整文件。断电时若还未写入启动菜单，仍需从电脑重新临时启动同一安装器。此续传针对 Windows 安装映像，WinRE 的 DISM 操作按完成阶段继续，无法从任意字节恢复。
- **Windows 维护 → 重装 Windows** 仅格式化现有 Windows 和恢复分区，重建 Windows 引导。保留 GPT、MSR、Android、macOS、Ubuntu 和三系统菜单。只需修复启动时选择 **修复 Windows 引导**，用 BCDBoot 重建 Windows 启动文件与 BCD，保留系统卷，不修复系统文件损坏或内核崩溃。维护要求 Windows 分区可由 WinRE 访问。独立重装在格式化后才检查写入 ESP 所需的实际空间。主机模拟中，复用已有微软引导资源时峰值约 766 MiB，重建全部资源约 787 MiB。若空间不足，原 Windows 已被清空，部署会暂停。
- **驱动更新中心** 独立读取本项目 WoA 仓库的正式版，显示可选标准包、T200 显卡和触控版本。选择后重新确认，安装器校验 GitHub 附件摘要并只添加选定的 INF 目录。选择标准包将添加全部 21 套驱动。驱动更新中心不会安装配件程序、导入证书或切换测试模式。驱动维护把所选驱动放入临时 WinRE，ESP 仅余 777 MiB 时，单独更新显卡或标准包的空间不足。入库检查同时匹配 INF 名和完整版本，实际绑定由 Windows 选择，不强制替换已有较新版本。
- 准备完成后，重启时若出现菜单请选择 Windows。维护和驱动操作通过临时 WinRE 执行，驱动维护在 DISM 前恢复原 BCD。驱动入库结果见 `C:\Erhai\drivers.txt`，详细日志见 `C:\Erhai\drivers.log`。若中断，请继续同一任务。全新安装与重装完成后继续选择 Windows，直至首次设置结束。

### GitHub 文件的下载来源

在 Windows 在线安装、独立重装或驱动更新的确认页，选择「自动」并勾选「允许第三方镜像加速」即可测速选源。也可以选一个镜像优先尝试。文件下载失败或 SHA-256 不符时，安装器会尝试其他可用来源。选择「GitHub」或保持默认不勾选时只直连 GitHub。

镜像用于 GitHub 发行附件，包括 WoA 驱动包。系统映像和恢复环境仍从微软 CDN 下载。仅修复 Windows 引导无需 GitHub 文件，不显示选源。驱动中心直接向 GitHub 查询正式版信息，网络不可达时可用安装器内置的 WoA v1.4.1 清单。续传仍核对原任务的版本和摘要。驱动包完整校验通过后才会开始格式化。

镜像按字节范围读取。`tools/installer/windows-arm64.json` 的文件偏移、长度和 SHA-256 对应微软官网校验值为 `cd573df724862300895d0f5d0836e663756d22cc4e964c752efdc05b4fc09e8b` 的原始 ISO。安装获取约 7.3 GiB 的 install.wim，维护只取其中约 777 MiB 的独立 WinRE 及引导文件。索引更换镜像、链接失效或服务器不支持 Range 时无法开始，需重试或使用匹配版本。实际包内没有微软镜像。

本地构建沿用下文打包流程，另设 `MINGW_INCLUDE` 供 ARM64 绑定工具编译，并在工作目录的 `private/media/ubuntu.squashfs` 放置经核对的 Ubuntu v1.0.2 根文件系统，提取与安装器内核匹配的 ntfs3 模块。公开包不读取个人 Windows 介质。Ubuntu 布局从 mainline 的 v1.0.2 Release 取回三段根文件系统，在平板本机生成启动文件。

## 可选的电脑制备与 USB 传输

仅在希望从电脑传输自己的安装介质时执行下列步骤。在线安装可跳过本节。

从本仓库 [v1.4.1 正式版页面](https://github.com/feei-111/onepluspad-2pro-multiboot/releases/tag/v1.4.1) 下载 v1.4.1 源码和七个多系统文件，包括 `installer.img`、四个 `erhai-prebuilt-*.tar.zst`、`prebuilt-manifest.json` 和 `PREBUILT-SHA256SUMS`。另有四个 WoA 附件，初装只需其中的标准驱动包。可用 `WoA-SHA256SUMS.txt` 校验三个 ZIP。以下步骤使用 Linux 主机，在解压后的源码目录中执行。需要 Python 3.12 或更新版本、cpio、wimlib、Clang、LLVM、LLD、MinGW-w64 头文件、adb 和 fastboot。将七个附件放到源码目录外的 `../dist/v1.4.1/`。

准备以下本地输入。

- 将微软 Windows 11 ARM64 中文版 ISO 中的 `sources/install.wim`、`efi/` 和 `boot/` 按原目录复制到 `../private/windows/`。安装器从索引 3 的 Windows 11 专业版中提取 ARM64 WinRE。其他索引不适用。
- 将本版附带的 [Erhai-WoA-Drivers-Standard-225-209.zip](https://github.com/feei-111/onepluspad-2pro-multiboot/releases/download/v1.4.1/Erhai-WoA-Drivers-Standard-225-209.zip) 原样放入 `../private/`。v1.4.1 安装器已包含 20261231 版 WoA UEFI。
- 将 `MINGW_INCLUDE` 设为本机包含 `windows.h` 的 MinGW-w64 目录。将 `SERIAL` 设为平板的 fastboot 序列号。

```bash
dist=../dist/v1.4.1
private=../private
mkdir -p "$private/media"
(cd "$dist" && sha256sum -c PREBUILT-SHA256SUMS)
tools/woa/build-probe "$private/pe" "$MINGW_INCLUDE" bind
python3 -B tools/woa/make-deploy.py "$private/windows" "$private/Erhai-WoA-Drivers-Standard-225-209.zip" "$private/pe/bind.exe" "$private/media/pe"
```

上述命令会一并生成 `media/pe/` 和 `media/install.pwm`，两者需配套使用。请用本版工具同时重新生成两者，直接绑定旧介质会沿用旧驱动和部署脚本。请在电脑时间准确时构建，部署工具会把过早的固件时钟校正到工具构建时间。

仅 Android + Ubuntu + Windows 需要在绑定前另行执行 `bash tools/woa/make-ubuntu /path/to/ubuntu-pad2pro-v1.0.2-rootfs.squashfs "$private"`。此步骤使用 [Ubuntu v1.0.2](https://github.com/yzddmr6/onepluspad-2pro-mainline/releases/tag/v1.0.2) 合并后的 SquashFS，需安装 unsquashfs 和 aarch64-linux-gnu-gcc。

下一步会在电脑上生成新的 `../private/release/`，其中的镜像绑定了自己的文件清单。使用这个镜像和同一目录下的配套文件。将已解锁的平板置于 bootloader fastboot 并保持 USB 直连。

```bash
python3 -B tools/woa/repack.py "$dist" --bind "$private"
fastboot -s "$SERIAL" boot "$private/release/installer.img"
python3 -B tools/woa/serve.py "$private" --serial "$SERIAL"
```

等电脑显示 `USB media ready`，再在平板选择布局。安装器只需临时引导，不能把它直接刷入 boot。不要上传个人生成的介质或绑定后的镜像。

## 已绑定介质的检测

从 v1.0.3 起，选择包含 Windows 的全新安装布局并点击「继续」时，安装器会检查介质。旧版 v1.0.2 在确认安装后才检查。

- 旧版提示「尚未绑定」时，请按上面的步骤从电脑启动绑定后的镜像。仅连接数据线无法补齐清单。
- 已绑定的 USB 版找不到介质服务时，请直连电脑并启动 `serve.py`。电脑显示 `USB media ready` 后点「重新检测」。返回布局页时保留已选地区和容量。
- 使用局域网介质服务时，先连接电脑所在的局域网。连错网络时可点「更换网络或代理」。若文件不匹配，请确认电脑提供的是绑定时的同一套介质。
- 纯 Windows、Android + Windows 和 Android + Ubuntu + Windows 通过 USB 获取介质时无需为此连接 Wi-Fi。含 macOS 的布局仍需联网获取 macOS 文件。

重新检测通过后仍需手动确认安装。请保持介质服务运行，直到平板自动重启。

## 从 USB 介质安装时会发生什么

1. 电脑用 `fastboot boot` 临时启动改版安装器。电脑端 `tools/woa/serve.py --serial` 校验媒体后等待平板请求，触屏仍由平板控制。Windows 介质经直连 USB 数据线传输，无需 U 盘和扩展坞。macOS 组装沿用上游的联网下载流程。
2. 在「全新安装」选择布局、地区和容量。包含 macOS 时按原流程设置管理员。确认页按 GiB 向下取整。长按确认前不会重新分区。
3. 安装器核对当前 GPT、固件、安装环境以及介质清单。正式全新安装改写 GPT 尾部、格式化 ESP、擦除 userdata 和 metadata，并重建 macos_nvram。保留 Android 系统固件和当前 init_boot_a、vendor_boot_a。T200 的 userdata 位置与原来相同，用户数据仍会清空。
4. 安装器组装 macOS 或写入 Ubuntu，格式化 NTFS 系统卷及恢复卷。每 8 MiB 核对一次传输内容。Linux 下的 wimlib 把原始 install.wim、Drivers 目录和设备修复脚本一起搬到 Windows 卷，随后用 ntfscat 回读完整的 install.wim 并比较 SHA-256。这样避免了直接从 Linux 展开 Windows 时丢失扩展属性的问题。
5. 安装器将基于 WinRE 的部署环境放到共享 ESP。v1.4.1 使用上文的原生 GPU 初始化流程。
6. 部署环境的 bind.exe 对照磁盘和分区 GUID、类型、位置与容量，将 ESP、Windows 和恢复分区映射为 S、W、R。仅在 C 和 W 指向同一目标卷时才使用 C 作为 DISM 的系统路径。
7. DISM 应用 Windows 11 专业版索引 3，离线添加 21 套驱动，逐个核对入库的 INF 和完整版本，然后安装 T200 配件并导入测试证书。安装器将未经修改的系统恢复镜像放到恢复分区。BCDBoot 生成引导后，安装器核对启动管理器、默认加载器和系统卷对应的 GPT 标识，并设置 BCD 的 System 和 TreatAsSystem。校验通过后清理临时引导文件。
8. 后续重启继续选择 Windows，直至完成首次设置。T200 菜单默认仍是 macOS，倒计时 5 秒。

## 排查驱动

- 本机实测使用 Windows 11 专业版 ARM64 26300.9457。原 WinPE 创建 DISM 会话时返回 0x80004002。改用同镜像内的 WinRE 后，DISM 返回 0，21 份 INF 都已入库。新部署流程的日志在 `C:\Erhai\drivers.log` 和 `C:\Erhai\drivers.txt`。
- WoA v3 使用项目自己的签名。实机此前已由用户授权导入两张项目证书，在线安装仍报 0xE0000243。离线日志仍有 0x800B0109，但完成了入库。实测未启用 Windows 测试模式。v1.4.1 仅导入上述 T200 证书。此前使用 R15 的 .225 仍遇到 Windows 启动转圈冻结，尚未确定根因。v1.4.1 的自动部署和 ARM64 版 T200 工具尚未在真机验证。
- 若已入库的 Wi-Fi、音频或温控仍报代码 28，在管理员命令提示符运行 `C:\Erhai\RepairDevices.cmd`。它仅移除这三类设备中报代码 28 的实例，保留驱动包并扫描全机硬件变化，随后对代码 10 的传感器请求重启，最后列出剩余异常。已有系统可直接使用本分支的 `tools/woa/repair-devices.cmd`，无需重装。
- 若设备管理器没有 `ACPI\HMRG0830`，已有驱动也无法绑定显卡。使用 20261231 固件时，检查共享 ESP 的 `fw/gen80000_zap.mbn` 是否与 WoA v3 的 `11_qcom_gpu` 版本一致。macOS 源码树中同名文件的摘要不同。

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

原 1 GiB ESP 无法同时容纳部署版 WinRE、引导文件和安装环境。调整后 ESP 与 WinRE 合计仍为 3 GiB。Windows 单系统保留 16 GiB 最小 userdata，不展示 Android。Android + Windows 及 Android + Ubuntu + Windows 将末尾可分配空间给 Windows。原有四种方案沿用原逻辑，包括原有 Ubuntu 预留方式。新增含 Ubuntu 和 Windows 的方案使用已校验的 Ubuntu v1.0.2 根文件系统及 /boot/erhai 启动文件，尚未验证真机启动及传感器。

## 日常更新

如果从旧版只更新了 v1.3.0 安装环境，开机菜单仍有 Windows，但安装器的「默认系统」中没有，请选择「检查新版本」更新到 v1.4.1。重启后再次进入「安装与更新」，即可查看和选择 Windows。仅打开列表不会修改默认系统。若还需要升级 macOS，再选择「更新到 1.4.1」。无需全新安装或重新绑定 Windows 介质。

从 v1.0.1 至 v1.2.0 升级时，先从启动菜单进入「安装与更新」，联网检查新版本并更新安装环境。重新进入新版安装器，含 macOS 的布局可继续选择保留数据的系统更新。仅更新安装环境不会改写 `boot_a` 或补装 Windows 驱动。已经修好显卡和驱动的设备无需重装。只需重新匹配已入库驱动的用户可直接使用上面的修复脚本。

含 Windows 的布局不提供 macOS 扩容。升级到 v1.3.0 后，可通过 macOS 状态栏获取后续版本。仅更新安装环境时，如果旧引导仍使用原来的 Windows 启动编号，平板会提示重启后手动选择「安装与更新」。

「检查新版本」默认读取 `feei-111/onepluspad-2pro-multiboot` 的 GitHub Releases。安装器、校验清单和 macOS 移植组件使用这个仓库的版本附件。上游只用于开发时同步代码。没有符合条件的新版本时继续使用当前版本。平板会校验安装器摘要、版本和多系统标记，校验失败时保留原有菜单入口。

发布标签使用 `v主版本.次版本.修订号`。多系统安装文件为 `installer.img`、`PREBUILT-SHA256SUMS`、`prebuilt-manifest.json` 以及四个 `erhai-prebuilt-*.tar.zst`。发布前应使用对应版本构建、验证兼容性。当前私有测试包包含本地介质地址和清单。不要直接上传私有目录、Windows 介质和用户配置。

T200 从 USB 初装时，电脑端介质服务提供与安装器匹配的安装环境和四个预编译包，平板在分区前按内置清单校验。原先的 Apple 系统文件下载方式保持不变。此处的局域网地址只用于指定的本地介质服务。

保留数据更新 macOS 时使用已有系统盘，按上游事务更新系统组件和受管的 EFI 文件。重装 macOS 时保留微软目录、ARM64 默认引导和已有分区。原版电脑安装包仍只用于旧四种布局，不能拿旧的 258.96 GiB 系统盘覆盖 T200。

## 同步上游正式版

[Sync upstream stable](https://github.com/feei-111/onepluspad-2pro-multiboot/actions/workflows/sync-upstream.yml) 每六小时检查一次，也可在 GitHub Actions 中选择 `main` 手动运行。任务按上游最新正式 Release 的标签同步，跳过预发布版和未发布提交。同步源码不会发布新版本或触发平板升级。

- `upstream` 保留上游原始提交。未改动工作流且无冲突时，任务将该提交合入 `main`，同步安装器版本和 SHA-256。
- 上游改动 `.github/workflows/` 时，任务保留 `upstream` 和 `main`，从 `main` 开一个仅预填安装器版本和 SHA-256 的草稿 PR。按正文核对工作流和标签提交后，用具备工作流写权限的账号快进 `upstream`，再把原始提交合入草稿分支。解决列出的源码冲突、测试并推送后才能合并。无需给定时任务配置个人令牌。
- 未改动工作流但有合并冲突时，任务从对应的上游提交创建 `sync/upstream-v…` 分支和一个 PR。`main` 保持原样，后续任务等待这个 PR 处理完毕。
- 人工或 AI 可按 PR 内的命令将 `origin/main` 合入 PR 分支，处理冲突后核对 `tools/woa/package.py` 的版本和摘要。测试通过后用 **Create a merge commit** 合并，保留上游提交历史。仅关闭 PR 会让下次检查重新尝试。

## 维护者从上游基础镜像打包

从 Git 克隆的源码打包前，请运行 `git submodule update --init -- woa`。打包脚本从 `woa/` 读取许可声明，放在安装环境的 `/usr/share/doc/erhai-woa/`。源码 ZIP 不含子模块内容，使用上文的发行附件绑定 Windows 介质时无需另行获取子模块。

当前源码还需在工作目录的 `inputs/` 下放入两个构建输入。

- `erhai-uefi-20261231.img` 的 SHA-256 应与 `tools/boot-hook.py` 的 `WOA_SHA256` 一致。该镜像由本机维护者提供，旧版 v3 附件中的 20261223 镜像不适用。
- `Erhai-WoA-Drivers-Standard-1226-1942.zip` 来自[上游 WoA v3](https://github.com/zlj857857-alt/onepluspad-2pro-woa/releases/tag/v3-drivers-20261226)。打包时只提取其中的 `Drivers/11_qcom_gpu/gen80000_zap.mbn`，并独立核对 `tools/installer/woa.py` 中的 `ZAP_SHA256`。

从 `tools/woa/package.py` 读取 `UPSTREAM_VERSION`，将该版上游的七个发行附件放在工作目录的 `inputs/v<上游版本>/`。例如本 Fork 的 v1.4.1 使用 `inputs/v1.3.0/`。准备好已编译的 ARM64 安装界面和启动组件、WoA UEFI、arm64.sha256 所列 Ubuntu 包、解包后的 squashfs 工具和主机 QEMU 后，从仓库根目录执行以下命令。公开打包需要原版 Ubuntu SquashFS 来提取 ntfs3 模块，不读取个人 Windows 介质。

```bash
python3 -B tools/woa/package.py ../multiboot-work --public
```

从 `../multiboot-work/dist/v<本仓库版本>/` 发布七个多系统文件，版本号由源码根目录的 `VERSION` 给出。另附 [WoA v1.4.1](https://github.com/feei-111/onepluspad-2pro-woa/releases/tag/v1.4.1) 的三个 ZIP 和 `WoA-SHA256SUMS.txt`，共 11 个附件。四个 macOS 预编译包沿用上游内容，支持 Windows 的启动组件位于安装器内部。Windows 默认在线安装，也可按本文的 USB 流程绑定个人介质。

## 已验证的范围

- v1.3.0 已通过 27 组相关主机测试、公开与绑定镜像校验和两轮模拟 USB 断线重连。用 v1.2.0 的更新器验证了模拟发布列表和新版安装镜像。尚未实测真机跨版本升级。
- v1.1.0 已通过 14 组相关主机测试、公开与绑定镜像校验和两轮模拟 USB 断连重连。T200 真机升级仍待验证。
- v1.0.3 的提示和重新检测已通过中英文界面测试与两轮模拟 USB 断连重连测试，尚未在平板上实测这一新流程。
- 原版 WoA 和临时 Stage 0 直达分支均能由内置 ESP 启动只读探测版 WinPE，识别原有双系统 GPT。
- 电脑测试包含 256/512 GB 的八个布局、四种新布局的模拟安装、T200 的模拟更新和重装、USB 伪终端完整传输以及 128 GiB NTFS 文件读回。
- OPD2413 真机分步验证了正式菜单进入 Windows、Windows 桌面、macOS 自动登录、21 套驱动入库、触控、蓝牙、Wi-Fi、扬声器和 Adreno 830。修复后的正式 boot_a 已写入并回读，重启后设备管理器未见异常。
- 本分支整合后的无人值守全新部署尚未从头实测。Android 清盘后的首次启动、系统恢复、跨版本升级、视频硬解和其余三种 Windows 布局仍需实机验证。
