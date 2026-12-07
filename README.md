# WinPulse — Windows 统一自启与服务调度桌面管家

专为 Windows 打造的轻量级**开机自启管理 + 无黑框进程调度 + 内嵌 Web 工作台**桌面应用。  
把原本需要写一堆 `.bat`、弹出一堆黑色命令行窗口的本地服务（如 Kavita、FRP、Node.js / Python 后台服务等），统一收拢进一个沉稳克制的桌面窗口里集中管理。

---

## ✨ 核心特性

- **彻底告别命令行黑框**：所有 `.exe`、`node`、`python`、`.bat`/`.cmd` 均以静默后台进程组（`CREATE_NO_WINDOW`）运行，不弹任何 cmd 窗口。
- **可折叠左侧边栏 + 极简工作台**：支持单键折叠侧边栏，48px 单行顶栏，留出最大化可视操作空间；概览卡片支持一键全部启停与单服务精细操控。
- **实时多标签控制台**：内置 WebSocket 实时日志流，自动自适应 UTF-8 / GBK 编码并清洗 ANSI 转义符；支持 `ERROR` / `WARN` / `INFO` 语义配色高亮、关键词实时过滤、复制与日志持久化落盘（`logs/`）。
- **内嵌 Web 操作界面（0 额外内核体积）**：直接复用系统 Edge WebView2 内核，在每个服务的【终端 / Web】间一键切换，支持持久化 Cookie/LocalStorage，并内置 **Web 凭据保存与自动填入登录**（兼容内存 Session 重启失效的服务）。
- **外部进程识别与接管重启**：能自动识别电脑上已经由外部启动的同服务进程（显示为「外部运行」），支持直接停止或一键「接管重启」以捕获实时日志。
- **崩溃守护 & 熔断保护**：支持自定义启动延迟（如等网络就绪后再拉起 FRP）和异常退出自动重启；60 秒内连续异常退出 5 次自动熔断暂停，防止端口冲突死循环。
- **单实例防多开 & 系统托盘常驻**：Windows 内核级命名互斥锁（Named Mutex）防止重复运行；点击关闭按钮最小化至托盘，开机支持静默驻留后台拉起全部自启项。

---
<img width="1900" height="1021" alt="主界面" src="https://github.com/user-attachments/assets/a8c51a8b-25c2-4607-b71e-1a4d2b788640" />

<img width="1900" height="1021" alt="卡片界面" src="https://github.com/user-attachments/assets/c75ac7b0-fcea-4c34-be3f-990b826c981c" />
---

## 💻 运行环境与依赖说明

### 方式一：直接运行成品绿色版（无需安装 Python）

如果直接下载 Releases 中的独立打包版（`WinPulse.exe`）：

| 环境要求 | 说明 |
| :--- | :--- |
| **操作系统** | Windows 10 (1809 及以上) / Windows 11（64 位） |
| **渲染内核** | **Microsoft Edge WebView2 Runtime**（Win11 已系统自带；部分精简版 Win10 如缺少，可从微软官网下载 Evergreen Bootstrapper 安装） |
| **运行库** | 无需配置 Python 环境，解压即用 |
| **外部脚本运行时** | **仅当您托管的服务本身依赖外部环境时才需要**（例如托管 `node xxx.js` 需本机已安装 Node.js；托管 `python xxx.py` 需本机已安装 Python 且位于系统 `PATH` 中） |

---

### 方式二：从源码运行或自行打包

如果您希望修改源码、二次开发或自行重新编译 `WinPulse.exe`：

#### 1. 基础环境要求
- **Windows 10 / 11 (x64)**
- **Python 3.10+**（推荐 **Python 3.12**）
- **Microsoft Edge WebView2 Runtime**

#### 2. Python 依赖库说明（见 [`requirements.txt`](./requirements.txt)）

| 依赖包 | 最低版本要求 | 用途 |
| :--- | :--- | :--- |
| `fastapi` | `>=0.115.0` | 提供本地 HTTP REST API 与静态页面服务 |
| `uvicorn` | `>=0.30.0` | 运行 FastAPI 及 WebSocket 异步服务 |
| `websockets` | `>=13.0` | 实时推送各个托管进程的控制台日志流 |
| `psutil` | `>=6.0.0` | 跨进程树资源采样（CPU/内存）、外部运行进程探测与进程树优雅终止 |
| `pywebview` | `>=5.3` | 调起 Windows Edge WebView2 原生桌面窗口与系统原生文件/目录选择弹窗 |
| `pystray` | `>=0.19.5` | 创建 Windows 系统托盘图标与右键快捷菜单 |
| `Pillow` | `>=10.0.0` | 动态绘制系统托盘图标 |
| `pyinstaller` | `>=6.10.0` | 仅打包生成独立 `WinPulse.exe` 时需要 |

#### 3. 安装依赖与运行
```powershell
# 1. 安装全部依赖
python -m pip install -r requirements.txt

# 2. 如果需要初始示例配置，可复制一份（也可直接在界面添加）
copy config.example.json config.json

# 3. 源码模式直接启动桌面窗口
python main.py

# （可选）仅以静默托盘模式启动
python main.py --silent
```

#### 4. 打包生成独立绿色版 EXE
```powershell
python build.py
```
打包完成后，绿色免安装成品位于 `dist\WinPulse\WinPulse.exe`（`build.py` 会自动备份并无损还原 `dist\WinPulse\` 中已有的 `config.json`、`data\` 与 `logs\`）。

---

## 🚀 快速使用指南

1. **启动程序**：双击运行 `WinPulse.exe`（默认端口 `18800`，若重复打开会自动唤醒已隐藏在托盘的主窗口）。
2. **添加或编辑服务**：
   - 点击侧边栏或右上角 **【添加程序】**（弹窗仅点击右上角 `×` 或「取消」才会关闭，避免误触丢失内容）；
   - 输入自定义程序名称、执行命令（支持点「浏览」选 `.exe`、或填 `node` / `python` 搭配参数与工作目录）；
   - 如服务自带网页端，填入 **Web 操作界面地址**（可选填 **Web 用户名 / 密码** 并开启自动登录）。
3. **接管已运行服务**：若添加的服务此前已在系统后台运行，WinPulse 会显示为青色 **「外部运行」**，点击 **「接管重启」** 即可平滑切换至 WinPulse 托管并查看实时日志。
4. **开启统一自启**：在左侧边栏底部开启 **「开机自启」** 开关，WinPulse 将在当前用户登录时以 `--silent` 静默驻留托盘并按设定延迟依次拉起您的服务。

---

## 📁 项目结构

```text
Launcher/
├── app/
│   ├── static/
│   │   └── index.html       # 桌面控制台单页前端（暗黑侧边栏 UI + 终端高亮 + Web 视图）
│   ├── autostart.py         # Windows 注册表开机自启读写
│   ├── manager.py           # 进程树管理、外部进程识别、崩溃熔断与日志流采集
│   ├── server.py            # FastAPI 后端接口、WebSocket 日志广播与单实例唤醒接口
│   └── tray.py              # Windows 系统托盘常驻与右键菜单
├── build.py                 # PyInstaller 打包脚本（含用户数据无损备份还原）
├── main.py                  # 主入口（内核单实例互斥锁 + 原生 WebView2 窗口 + 自动填充桥）
├── config.example.json      # 配置文件结构示例（脱敏模板）
├── requirements.txt         # Python 依赖清单
├── .gitignore
├── LICENSE                  # GNU General Public License v3.0
└── README.md
```

---

## 🔒 隐私与配置迁移

- 所有配置、Web 登录态与日志均保存在可执行文件同级目录，**不联网、无任何遥测上报**：
  - `config.json`：所有托管服务配置（含可选保存的 Web 密码）
  - `data/webview/`：WebView2 持久化缓存与 Cookie
  - `logs/`：各服务的历史输出日志
- 换机或重装迁移时，直接复制 `config.json`（及可选 `data/`）到新目录即可恢复全部配置。

---

## 📄 开源协议

本项目基于 **GNU General Public License v3.0 (GPL-3.0)** 开源协议发布，详情请参阅 [LICENSE](./LICENSE)。
