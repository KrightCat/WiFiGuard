<p align="center">
  <img src="assets/wifiguard.png" width="92" alt="WiFiGuard">
</p>

<h1 align="center">WiFiGuard</h1>

<p align="center">
  Windows 双网卡 Wi-Fi 管理、网络评测与断线切换工具<br>
  <sub>Dual Wi-Fi monitoring and failover for Windows · Python 3.11 · WebView2 · MIT</sub>
</p>

用一张无线网卡维持当前连接，让另一张网卡轮流试连候选网络。WiFiGuard 分别验证两张网卡能否访问互联网，比较信号、延迟、丢包和抖动。平时可以保持当前网络，断网时尝试恢复，也可以主动比较后再决定是否切换。

## 开始使用

推荐 Windows 11 x64、64 位 Python 3.11（包含 Tcl/Tk）和 [Microsoft Edge WebView2 运行时](https://developer.microsoft.com/microsoft-edge/webview2/)。双网卡监控需要两张可独立连接的无线网卡。只有一张时仍可查看附近网络、流量和使用主网卡逐网评测。

下载源码并解压到当前用户可写的目录，或在 PowerShell 中运行

```powershell
git clone https://github.com/KrightCat/WiFiGuard.git
Set-Location WiFiGuard
py -3.11 main.py
```

运行源码无需安装额外 Python 包。玻璃界面无法加载时，可用 `py -3.11 main.py --classic` 启动经典界面。

1. 在 **设置 → 网卡** 核对主用网卡与检测网卡。首次识别优先把已连接且有 IPv4 地址的网卡设为主用。可以手动调整分工。
2. 在 Windows 中用两张网卡分别连接并保存希望使用的网络。先在 **附近网络** 检查每张卡都能看见哪些网络，点名称查看详情。
3. 选择模式，点 **开始监控**。自动切换需要管理员权限。监控会调整网卡跃点数，停止时尝试恢复原优先级。
4. 想先试一次，可以打开 **网络评测 → 后台评测并推荐**。要实际测试主网卡的接收效果，再选 **主网卡逐网评测**。

> 主网卡逐网评测会依次切换当前 Wi-Fi，通话、游戏或下载可能中断。评测结束或取消后会尝试恢复原连接。原网络得分最高时直接显示结果，其他网络胜出时先询问。

## 选择模式

| 模式 | 检测范围 | 什么时候切换 |
| --- | --- | --- |
| 自动 | 循环评估符合设置的网络，维护可用备用网络 | 主网正常时保持连接，确认断网后尝试恢复 |
| 快速 | 轮流测量候选网络，并测量当前网络作为基准 | 出现明显优势时自动切换，默认至少高 5 分，两次优选切换间隔 120 秒 |
| 手动 | 勾选指定网络，持续观测并与当前连接比较 | 正常联网时先推荐再确认。断网时可在勾选范围内自动恢复，无需等待推荐冷却 |

**搜索只影响列表显示。** 设置中的名称筛选才决定候选范围。留空表示不限名称和频段，`*` 匹配任意长度，`?` 匹配一个字符。例如 `Office-*` 可以匹配 `Office-East` 和 `Office-West`。筛选匹配整个名称，忽略大小写。

## 连接与隐私

- **默认只自动使用目标网卡上已有 Windows 配置的网络。** 未保存的开放网络须在“信任的开放网络”中逐行添加完整名称，或在手动模式明确勾选。信任名单按完整名称区分大小写。名称相同的开放接入点无法仅靠 SSID 核验身份。
- “连接”按钮用于一次主动连接。开放网络用临时配置，已有配置直接复用。输入密码连接受支持的加密网络时由 Windows 保存配置。其他认证方式请先用系统设置连接。
- 名称筛选、可信开放网络、保护热点、游戏进程和允许并行检测的隧道都默认为空。可直接通过设置修改。需要手动编辑时，先退出，再参考 [config.example.json](config.example.json)。配置文件名为 `config.json`，遗漏字段采用 [engine.py](engine.py) 中的默认值。
- 联网探测按网卡绑定 IPv4 地址，默认通过 DNS 和 HTTPS 检测 `www.baidu.com`、`www.qq.com`，DNS 与质量测试目标包括 `223.5.5.5` 和 `119.29.29.29`。这些地址可在设置中调整。网络屏蔽探测服务时，检测结果可能与浏览器体验不同。
- **少量下载测速默认关闭。** 在 **设置 → 评测** 开启后，适用的评测会从 `speed.cloudflare.com` 请求两次 1 MiB 样本，在内存中读取。每批预算 8 MiB，逐网评测可以运行多批。结果只作比较参考。
- 配置、日志、网卡标识、网络名称、评测历史及优先级恢复记录保存在本地。WebView2 使用当前用户的应用数据目录。反馈问题时请先隐去网络名称、地址和设备标识，避免上传 `config.json` 或 `runtime/`。

## 其他功能

- **游戏保护**　在网卡设置中逐行填写游戏可执行文件名，例如 `ExampleGame.exe`。监控时只匹配进程名。游戏运行期间暂停常规比较，按近期成绩预连备用网络，失败则尝试下一名。备用连接准备好后停止轮换，接管前再验证联网。切换出口仍可能使现有会话重连。
- **手机热点与 USB 共享**　填写需要保护的热点完整名称，连接后暂停常规换网。手机 USB 共享启用时暂停 Wi-Fi 监控。其他网卡或 VPN 成为上网出口时，默认暂停比较。
- **无线信息**　查看 Windows 提供的接入点、频段、信道和信号数据。距离是根据信号估算的参考值。无线监听读取扫描缓存，不抓取通信内容。
- **设备与桌面**　支持切换主用 Wi-Fi、外置网卡丢失提醒与重扫、托盘控制、开机静默启动和网速悬浮窗。实时流量也可以显示以太网和 USB 共享。

## 打包与测试

在 Windows x64 的项目根目录执行。打包脚本会创建独立的 `.build-venv`、安装 [构建依赖](requirements-build.txt)，并生成 `dist\WiFiGuard.exe`。登录自启请在 EXE 放到固定位置后开启，移动前先关闭自启。

```powershell
py -3.11 build_exe.py
```

以下检查使用模拟网卡和隐藏界面，不需要切换真实网络。玻璃界面和托盘测试需要 WebView2。

```powershell
py -3.11 -m unittest discover -s tests
py -3.11 main.py --glass-self-test --report glass.log
py -3.11 main.py --tray-self-test --report tray.log
py -3.11 main.py --ui-self-test --report classic.log
```

测试覆盖候选授权、双网卡分工、断线恢复、游戏备用、设置与界面交互。真实的断线时间与网卡驱动、路由器和 DHCP 响应有关。

## 许可证

WiFiGuard 源码采用 [MIT 许可证](LICENSE)。随附的 Microsoft WebView2Loader x64 组件保留其[原始许可证](vendor/LICENSE.txt)和[第三方声明](vendor/NOTICE.txt)。程序加载前会校验随附 DLL 的 SHA-256。
