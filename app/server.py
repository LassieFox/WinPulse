import os
import sys
import psutil
import asyncio
from typing import Optional
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from .manager import manager, LOGS_DIR
from .autostart import is_autostart_enabled, set_autostart

app = FastAPI(title="WinPulse Launcher API")

if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
    STATIC_DIR = os.path.join(getattr(sys, '_MEIPASS', BASE_DIR), "app", "static")
    if not os.path.exists(STATIC_DIR):
        STATIC_DIR = os.path.join(BASE_DIR, "app", "static")
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    STATIC_DIR = os.path.join(BASE_DIR, "app", "static")

class ProgramConfigModel(BaseModel):
    id: Optional[str] = None
    name: str
    cmd: str
    args: Optional[str] = ""
    cwd: Optional[str] = ""
    web_url: Optional[str] = ""
    web_username: Optional[str] = ""
    web_password: Optional[str] = ""
    web_auto_login: Optional[bool] = True
    auto_start: Optional[bool] = True
    auto_restart: Optional[bool] = True
    start_delay: Optional[int] = 0
    restart_delay: Optional[int] = 5
    env: Optional[dict] = {}

class AutostartSettingModel(BaseModel):
    enabled: bool

@app.get("/api/status")
async def get_status():
    # 系统总体资源占用
    sys_cpu = psutil.cpu_percent(interval=None)
    mem = psutil.virtual_memory()
    
    programs_data = [p.to_dict() for p in manager.processes.values()]
    running_count = sum(1 for p in programs_data if p["status"] in ("running", "external"))
    
    return {
        "system": {
            "cpu_percent": sys_cpu,
            "memory_percent": mem.percent,
            "memory_used_gb": round(mem.used / (1024**3), 2),
            "memory_total_gb": round(mem.total / (1024**3), 2),
        },
        "launcher": {
            "autostart": is_autostart_enabled(),
            "total_programs": len(programs_data),
            "running_programs": running_count,
        },
        "programs": programs_data
    }

@app.post("/api/programs")
async def add_program(model: ProgramConfigModel):
    if not model.cmd.strip():
        raise HTTPException(status_code=400, detail="执行命令不能为空")
    proc = manager.add_process(model.model_dump())
    return {"success": True, "program": proc.to_dict()}

@app.put("/api/programs/{proc_id}")
async def update_program(proc_id: str, model: ProgramConfigModel):
    proc = manager.update_process(proc_id, model.model_dump())
    if not proc:
        raise HTTPException(status_code=404, detail="程序不存在")
    return {"success": True, "program": proc.to_dict()}

@app.delete("/api/programs/{proc_id}")
async def delete_program(proc_id: str):
    ok = manager.delete_process(proc_id)
    if not ok:
        raise HTTPException(status_code=404, detail="程序不存在")
    return {"success": True}

@app.post("/api/programs/{proc_id}/start")
async def start_program(proc_id: str):
    proc = manager.processes.get(proc_id)
    if not proc:
        raise HTTPException(status_code=404, detail="程序不存在")
    proc.start()
    return {"success": True, "status": proc.status}

@app.post("/api/programs/{proc_id}/stop")
async def stop_program(proc_id: str):
    proc = manager.processes.get(proc_id)
    if not proc:
        raise HTTPException(status_code=404, detail="程序不存在")
    proc.stop()
    return {"success": True, "status": proc.status}

@app.post("/api/programs/{proc_id}/restart")
async def restart_program(proc_id: str):
    proc = manager.processes.get(proc_id)
    if not proc:
        raise HTTPException(status_code=404, detail="程序不存在")
    proc.restart()
    return {"success": True, "status": proc.status}

@app.post("/api/action/start_all")
async def start_all():
    manager.start_all()
    return {"success": True}

@app.post("/api/action/stop_all")
async def stop_all():
    manager.stop_all()
    return {"success": True}

@app.post("/api/settings/autostart")
async def toggle_autostart(model: AutostartSettingModel):
    ok = set_autostart(model.enabled)
    return {"success": ok, "autostart": is_autostart_enabled()}

@app.get("/api/programs/{proc_id}/logs")
async def get_logs(proc_id: str):
    proc = manager.processes.get(proc_id)
    if not proc:
        raise HTTPException(status_code=404, detail="程序不存在")
    return {"logs": list(proc.log_buffer)}

@app.delete("/api/programs/{proc_id}/logs")
async def clear_logs(proc_id: str):
    proc = manager.processes.get(proc_id)
    if not proc:
        raise HTTPException(status_code=404, detail="程序不存在")
    proc.log_buffer.clear()
    log_file = os.path.join(LOGS_DIR, f"{proc.id}.log")
    if os.path.exists(log_file):
        try:
            with open(log_file, "w", encoding="utf-8") as f:
                f.write("")
        except Exception:
            pass
    return {"success": True}

@app.post("/api/system/open_log_folder")
async def open_log_folder():
    if os.path.exists(LOGS_DIR):
        os.system(f'explorer "{LOGS_DIR}"')
    return {"success": True}

@app.websocket("/ws/logs/{proc_id}")
async def websocket_logs(websocket: WebSocket, proc_id: str):
    proc = manager.processes.get(proc_id)
    if not proc:
        await websocket.close(code=1008)
        return
        
    await websocket.accept()
    queue = asyncio.Queue()
    proc.log_subscribers.append(queue)
    
    # 先发送历史缓冲日志
    for log_item in list(proc.log_buffer):
        await websocket.send_text(log_item)
        
    try:
        while True:
            # 持续等待新输出并发送
            msg = await queue.get()
            await websocket.send_text(msg)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        if queue in proc.log_subscribers:
            proc.log_subscribers.remove(queue)

_show_window_callback = None


def set_show_window_callback(cb):
    """注册用于唤醒已有主窗口的回调函数"""
    global _show_window_callback
    _show_window_callback = cb


@app.post("/api/window/show")
async def show_main_window():
    if _show_window_callback:
        try:
            _show_window_callback()
            return {"success": True}
        except Exception as e:
            return {"success": False, "detail": str(e)}
    return {"success": False}


# 挂载静态文件
if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

@app.get("/")
async def serve_index():
    index_file = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_file):
        return FileResponse(
            index_file,
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return JSONResponse({"status": "Launcher backend running, static UI not found."})
