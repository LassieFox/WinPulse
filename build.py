import os
import sys
import shutil
import subprocess

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def build():
    print("=" * 60)
    print("正在构建 WinPulse 独立桌面程序 (PyInstaller)...")
    print("=" * 60)

    dist_dir = os.path.join(BASE_DIR, "dist", "WinPulse")
    backup_dir = os.path.join(BASE_DIR, "build", "_user_data_backup")

    # 1. 编译前自动保护用户已有配置、WebView2 登录数据与日志
    preserve_items = ["config.json", "data", "logs"]
    if os.path.exists(backup_dir):
        shutil.rmtree(backup_dir, ignore_errors=True)
    os.makedirs(backup_dir, exist_ok=True)

    backed_up = []
    for item in preserve_items:
        src = os.path.join(dist_dir, item)
        dst = os.path.join(backup_dir, item)
        if os.path.exists(src):
            try:
                if os.path.isdir(src):
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                else:
                    shutil.copy2(src, dst)
                backed_up.append(item)
            except Exception as e:
                print(f"[WARN] 备份 {item} 时提示: {e}")
    if backed_up:
        print(f"[OK] 已自动备份用户持久化数据: {', '.join(backed_up)}")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--onedir",
        "--windowed",
        "--name", "WinPulse",
        "--add-data", f"{os.path.join(BASE_DIR, 'app', 'static')};app/static",
        "--hidden-import", "uvicorn.logging",
        "--hidden-import", "uvicorn.loops",
        "--hidden-import", "uvicorn.loops.auto",
        "--hidden-import", "uvicorn.protocols",
        "--hidden-import", "uvicorn.protocols.http",
        "--hidden-import", "uvicorn.protocols.http.auto",
        "--hidden-import", "uvicorn.protocols.websockets",
        "--hidden-import", "uvicorn.protocols.websockets.auto",
        "--hidden-import", "uvicorn.lifespan",
        "--hidden-import", "uvicorn.lifespan.on",
        "--hidden-import", "websockets",
        "--hidden-import", "websockets.legacy",
        "--hidden-import", "websockets.legacy.server",
        os.path.join(BASE_DIR, "main.py")
    ]

    ret = subprocess.call(cmd, cwd=BASE_DIR)
    if ret != 0:
        print("打包失败，退出码:", ret)
        return False

    target_exe = os.path.join(dist_dir, "WinPulse.exe")
    if os.path.exists(target_exe):
        print(f"\n[OK] 打包成功！程序已生成至: {target_exe}")

        # 2. 还原备份的用户配置、登录态与日志
        for item in backed_up:
            src = os.path.join(backup_dir, item)
            dst = os.path.join(dist_dir, item)
            try:
                if os.path.isdir(src):
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                else:
                    shutil.copy2(src, dst)
                print(f"[OK] 已无损还原 {item}")
            except Exception as e:
                print(f"[WARN] 还原 {item} 时提示: {e}")

        # 兜底确保 config.json 与 logs 存在
        cfg_src = os.path.join(BASE_DIR, "config.json")
        cfg_dst = os.path.join(dist_dir, "config.json")
        if not os.path.exists(cfg_dst) and os.path.exists(cfg_src):
            shutil.copy2(cfg_src, cfg_dst)
            print("[OK] 已同步初始 config.json 到分发目录。")

        os.makedirs(os.path.join(dist_dir, "logs"), exist_ok=True)
        shutil.rmtree(backup_dir, ignore_errors=True)
        return True
    else:
        print("[ERROR] 未找到生成的 WinPulse.exe")
        return False

if __name__ == "__main__":
    build()
