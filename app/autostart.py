import os
import sys
import winreg

APP_NAME = "WinPulseAppLauncher"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"

def get_launcher_cmd() -> str:
    """获取启动器的静默启动命令"""
    if getattr(sys, 'frozen', False):
        # 如果是打包好的 exe 程序
        exe_path = os.path.abspath(sys.executable)
        return f'"{exe_path}" --silent'

    # 如果是源码 Python 运行模式
    script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    main_py = os.path.join(script_dir, "main.py")
    
    python_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(python_dir, "pythonw.exe")
    if not os.path.exists(pythonw):
        pythonw = sys.executable

    return f'"{pythonw}" "{main_py}" --silent'

def is_autostart_enabled() -> bool:
    """检查是否已经设置了开机自启"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except Exception:
        return False

def set_autostart(enabled: bool) -> bool:
    """开启或关闭开机自启"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                cmd = get_launcher_cmd()
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception as e:
        print(f"Error setting autostart: {e}")
        return False
