import os
import sys
import webbrowser
import threading
from PIL import Image, ImageDraw
import pystray
from pystray import MenuItem as item

from .manager import manager, LOGS_DIR
from .autostart import is_autostart_enabled, set_autostart

def create_tray_icon():
    """动态生成现代感高分辨率托盘图标 (火箭脉冲)"""
    width = 64
    height = 64
    image = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    dc = ImageDraw.Draw(image)
    
    # 绘制精致靛蓝圆角底板（与新主题强调色统一，深浅任务栏均清晰）
    dc.rounded_rectangle([4, 4, 60, 60], radius=16, fill=(99, 102, 241, 255))
    
    # 绘制闪电/启动箭头多边形
    points = [
        (35, 10),
        (16, 35),
        (32, 35),
        (29, 54),
        (48, 29),
        (33, 29)
    ]
    dc.polygon(points, fill=(255, 255, 255, 255))
    return image

class SystemTray:
    def __init__(self, port=18800, window=None, on_quit=None):
        self.port = port
        self.window = window
        self.on_quit_callback = on_quit
        self.icon = None

    def show_window(self):
        if self.window:
            try:
                self.window.show()
                self.window.restore()
                return
            except Exception:
                pass
        # 降级：如果无原生窗口或已销毁，用默认浏览器打开
        webbrowser.open(f"http://127.0.0.1:{self.port}")

    def toggle_autostart(self):
        current = is_autostart_enabled()
        set_autostart(not current)

    def is_autostart_checked(self, item):
        return is_autostart_enabled()

    def open_logs(self):
        if os.path.exists(LOGS_DIR):
            os.system(f'explorer "{LOGS_DIR}"')

    def quit_app(self):
        if self.on_quit_callback:
            self.on_quit_callback()
        if self.icon:
            self.icon.stop()
        if self.window:
            try:
                self.window.destroy()
            except Exception:
                pass
        os._exit(0)

    def run(self):
        menu = pystray.Menu(
            item('显示主控制面板', lambda: self.show_window(), default=True),
            pystray.Menu.SEPARATOR,
            item('一键全部启动', lambda: manager.start_all()),
            item('一键全部停止', lambda: manager.stop_all()),
            pystray.Menu.SEPARATOR,
            item('随 Windows 开机自启', lambda: self.toggle_autostart(), checked=self.is_autostart_checked),
            item('打开日志文件夹', lambda: self.open_logs()),
            pystray.Menu.SEPARATOR,
            item('退出启动器及所有服务', lambda: self.quit_app())
        )

        self.icon = pystray.Icon(
            "WinPulseLauncher",
            create_tray_icon(),
            "WinPulse 启动管理终端",
            menu=menu
        )
        self.icon.run()

    def start_in_thread(self):
        t = threading.Thread(target=self.run, daemon=True)
        t.start()
        return t
