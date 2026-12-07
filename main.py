import os
import sys

# 允许本地开发工具自由内嵌本地网页，并启用凭据、Cookie 与密码自动填充功能
os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
    "--disable-web-security "
    "--allow-running-insecure-content "
    "--disable-features=ThirdPartyStoragePartitioning "
    "--enable-features=PasswordManager,AutofillServerCommunication "
    "--enable-autofill-password-generation "
    "--save-password-bubble"
)

import time
import ctypes
import argparse
import threading
import urllib.request

SINGLE_INSTANCE_MUTEX_NAME = "Local\\WinPulse_SingleInstance_Mutex_v1"
_SINGLE_INSTANCE_HANDLE = None


def acquire_single_instance_mutex(mutex_name: str = SINGLE_INSTANCE_MUTEX_NAME):
    """通过 Windows 内核命名互斥锁防止多开；返回 (handle, already_exists)"""
    if sys.platform != "win32":
        return None, False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, mutex_name)
    err = ctypes.get_last_error()
    # ERROR_ALREADY_EXISTS = 183
    return handle, (err == 183)


def release_single_instance_mutex(handle):
    """释放互斥锁句柄"""
    if handle and sys.platform == "win32":
        try:
            ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(ctypes.c_void_p(handle))
        except Exception:
            pass


def notify_existing_instance(port: int):
    """通知已在运行的 WinPulse 实例显示并置顶主窗口"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/window/show",
            data=b"",
            method="POST",
        )
        opener.open(req, timeout=1.5)
    except Exception:
        pass

AUTOFILL_BRIDGE_SCRIPT = r"""
(function() {
  if (window.__winpulseAutofillBridge) return;
  window.__winpulseAutofillBridge = true;
  if (window === window.top) return;

  function isVisible(el) {
    if (!el) return false;
    var style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    var rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function setNativeValue(el, val) {
    try {
      var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
      setter.call(el, val);
    } catch (e) {
      el.value = val;
    }
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function findSubmitTarget(pwInput) {
    var form = pwInput.closest('form');
    if (form) {
      var sub = form.querySelector('button[type="submit"], input[type="submit"]');
      if (isVisible(sub)) return { btn: sub, form: form };
    }
    var scope = form || document;
    var candidates = Array.from(scope.querySelectorAll('button, input[type="submit"], [role="button"]')).filter(isVisible);
    var kw = /^(登录|登入|立即登录|确认登录|解锁|login|sign\s*in|log\s*in|submit|unlock)$/i;
    var kwLoose = /(登录|登入|解锁|login|sign\s*in|log\s*in|unlock)/i;
    for (var i = 0; i < candidates.length; i++) {
      var t = (candidates[i].innerText || candidates[i].value || '').trim();
      if (kw.test(t)) return { btn: candidates[i], form: form };
    }
    for (var j = 0; j < candidates.length; j++) {
      var t2 = (candidates[j].innerText || candidates[j].value || '').trim();
      if (kwLoose.test(t2)) return { btn: candidates[j], form: form };
    }
    if (form) {
      var btns = candidates.filter(function(b) { return (b.getAttribute('type') || '').toLowerCase() !== 'button'; });
      if (btns.length > 0) return { btn: btns[btns.length - 1], form: form };
    }
    return { btn: null, form: form };
  }

  window.addEventListener('message', function(e) {
    var d = e.data;
    if (!d || d.type !== 'winpulse-autofill') return;
    var procId = d.procId;
    var pwInputs = Array.from(document.querySelectorAll('input[type="password"]')).filter(isVisible);
    if (pwInputs.length === 0) {
      window.parent.postMessage({ type: 'winpulse-autofill-result', procId: procId, ok: false, reason: 'no-password-input' }, '*');
      return;
    }
    var pwInput = pwInputs[0];

    if (d.username) {
      var form = pwInput.closest('form');
      var allInputs = Array.from((form || document).querySelectorAll('input[type="text"], input[type="email"], input:not([type])')).filter(isVisible);
      var userInput = null;
      for (var i = 0; i < allInputs.length; i++) {
        if (allInputs[i] === pwInput) break;
        userInput = allInputs[i];
      }
      if (userInput) {
        userInput.focus();
        setNativeValue(userInput, d.username);
      }
    }

    pwInput.focus();
    setNativeValue(pwInput, d.password || '');

    setTimeout(function() {
      var target = findSubmitTarget(pwInput);
      if (target.btn) {
        target.btn.click();
      } else if (target.form && typeof target.form.requestSubmit === 'function') {
        target.form.requestSubmit();
      } else {
        pwInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
        pwInput.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
      }
      window.parent.postMessage({ type: 'winpulse-autofill-result', procId: procId, ok: true }, '*');
    }, 80);
  });
})();
"""



class DesktopJsApi:
    """暴露给前端页面的桌面原生能力（文件与目录选择对话框）"""
    def __init__(self):
        self._window = None

    def bind_window(self, window):
        self._window = window

    def browse_file(self, initial_dir: str = ""):
        if not self._window:
            return None
        directory = initial_dir if (initial_dir and os.path.isdir(initial_dir)) else ""
        try:
            file_types = (
                "可执行程序与脚本 (*.exe;*.bat;*.cmd;*.ps1;*.py;*.js;*.mjs)",
                "所有文件 (*.*)",
            )
            result = self._window.create_file_dialog(
                webview.FileDialog.OPEN,
                directory=directory,
                allow_multiple=False,
                file_types=file_types,
            )
            if result and len(result) > 0:
                return result[0]
        except Exception as e:
            print(f"browse_file error: {e}")
        return None

    def browse_folder(self, initial_dir: str = ""):
        if not self._window:
            return None
        directory = initial_dir if (initial_dir and os.path.isdir(initial_dir)) else ""
        try:
            result = self._window.create_file_dialog(
                webview.FileDialog.FOLDER,
                directory=directory,
            )
            if result and len(result) > 0:
                return result[0]
        except Exception as e:
            print(f"browse_folder error: {e}")
        return None


def run_api_server(port: int, fastapi_app):
    """在后台线程运行 FastAPI 服务"""
    import uvicorn
    config = uvicorn.Config(
        app=fastapi_app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        access_log=False
    )
    server = uvicorn.Server(config)
    server.run()


def main():
    global _SINGLE_INSTANCE_HANDLE

    parser = argparse.ArgumentParser(description="WinPulse 服务启动管家")
    parser.add_argument("--silent", action="store_true", help="静默模式启动 (开机自启常驻托盘，不弹出窗口)")
    parser.add_argument("--port", type=int, default=18800, help="WebUI 端口号，默认 18800")
    parser.add_argument("--no-gui", action="store_true", help="纯后台服务模式 (不创建原生窗口)")
    args = parser.parse_args()

    port = args.port

    # 0. 最先进行单实例检测（在导入 manager / 启动子进程前拦截，防止多开引发端口冲突）
    mutex_handle, already_exists = acquire_single_instance_mutex()
    if already_exists:
        release_single_instance_mutex(mutex_handle)
        if not args.silent:
            notify_existing_instance(port)
        return
    _SINGLE_INSTANCE_HANDLE = mutex_handle

    # 获取锁成功后再加载核心服务与 GUI 组件
    import webview
    from app.manager import manager
    from app.server import app, set_show_window_callback
    from app.tray import SystemTray

    # 1. 启动 FastAPI 后台 API 线程
    api_thread = threading.Thread(target=run_api_server, args=(port, app), daemon=True)
    api_thread.start()

    # 2. 自动拉起已勾选自启的服务
    manager.start_autostart_programs()

    def on_quit():
        print("正在退出 WinPulse 启动器，停止所有托管服务...")
        manager.stop_all()
        release_single_instance_mutex(_SINGLE_INSTANCE_HANDLE)

    # 3. 如果指定纯后台模式
    if args.no_gui:
        tray = SystemTray(port=port, on_quit=on_quit)
        tray.run()
        return

    # 4. 创建桌面原生窗口 (基于 Windows Edge WebView2 内核)
    url = f"http://127.0.0.1:{port}/?v={int(time.time())}"
    time.sleep(0.3)

    js_api = DesktopJsApi()
    window = webview.create_window(
        title="WinPulse",
        url=url,
        width=1280,
        height=840,
        min_size=(940, 620),
        background_color="#09090b",
        hidden=args.silent,
        js_api=js_api,
    )
    js_api.bind_window(window)

    def show_existing_window():
        try:
            window.show()
            window.restore()
            native = getattr(window, "native", None)
            if native is not None:
                def _bring_to_front():
                    try:
                        native.Show()
                        native.Activate()
                        native.TopMost = True
                        native.TopMost = False
                    except Exception:
                        pass

                if getattr(native, "InvokeRequired", False):
                    from System import Action
                    native.Invoke(Action(_bring_to_front))
                else:
                    _bring_to_front()
        except Exception:
            pass

    set_show_window_callback(show_existing_window)

    # 5. 绑定关闭事件：点击右上角 X 时隐藏至托盘，不退出
    def on_closing():
        try:
            window.hide()
            return False  # 阻止销毁窗口
        except Exception:
            return True

    window.events.closing += on_closing

    # 注册 CoreWebView2 文档注入脚本，支持跨端口 iframe 内自动填充与一键登录
    bridge_registered = False

    def register_autofill_bridge():
        nonlocal bridge_registered
        if bridge_registered:
            return
        try:
            native = getattr(window, "native", None)
            browser = getattr(native, "browser", None) if native else None
            wv = getattr(browser, "webview", None) if browser else None
            if wv is None:
                return

            def _do_register():
                nonlocal bridge_registered
                if bridge_registered:
                    return
                core = getattr(wv, "CoreWebView2", None)
                if core is not None:
                    core.AddScriptToExecuteOnDocumentCreatedAsync(AUTOFILL_BRIDGE_SCRIPT)
                    bridge_registered = True

            if getattr(native, "InvokeRequired", False):
                from System import Action
                native.Invoke(Action(_do_register))
            else:
                _do_register()
        except Exception as e:
            print(f"注册自动填充脚本提示: {e}")

    window.events.loaded += register_autofill_bridge

    # 6. 初始化并启动系统托盘线程，传入 window 句柄以便随时恢复显示
    tray = SystemTray(port=port, window=window, on_quit=on_quit)
    tray.start_in_thread()

    # 7. 主线程运行 GUI 消息循环，关闭无痕隐私模式并锁定持久化数据目录
    if getattr(sys, 'frozen', False):
        base_dir = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))

    storage_dir = os.path.join(base_dir, "data", "webview")
    os.makedirs(storage_dir, exist_ok=True)

    try:
        webview.start(
            gui="edgechromium",
            debug=False,
            private_mode=False,
            storage_path=storage_dir
        )
    except Exception as e:
        # 若环境异常无法调起 WebView2 则降级为托盘常驻模式
        print(f"原生窗口启动降级: {e}")
        tray.run()


if __name__ == "__main__":
    main()
