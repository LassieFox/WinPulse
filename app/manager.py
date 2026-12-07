import os
import sys
import json
import time
import uuid
import shlex
import shutil
import asyncio
import subprocess
import threading
from collections import deque
from datetime import datetime
from typing import Dict, List, Optional, Any
import psutil

if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
LOGS_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOGS_DIR, exist_ok=True)

class ManagedProcess:
    def __init__(self, config: dict, manager: "ProcessManager"):
        self.manager = manager
        self.id = config.get("id") or str(uuid.uuid4())[:8]
        self.name = config.get("name", "未命名程序")
        self.cmd = config.get("cmd", "")
        self.args = config.get("args", "")
        self.cwd = config.get("cwd", "")
        self.web_url = config.get("web_url", "")
        self.web_username = config.get("web_username", "")
        self.web_password = config.get("web_password", "")
        self.web_auto_login = config.get("web_auto_login", True)
        self.auto_start = config.get("auto_start", True)
        self.auto_restart = config.get("auto_restart", True)
        self.start_delay = config.get("start_delay", 0)
        self.restart_delay = config.get("restart_delay", 5)
        self.env = config.get("env", {})
        
        # 运行时状态
        self.process: Optional[subprocess.Popen] = None
        self.pid: Optional[int] = None
        self.status = "stopped"  # stopped, starting, running, external, crashed, stopping
        self.is_external = False
        self.started_at: Optional[float] = None
        self.restart_count = 0
        self.manual_stopped = False
        self._crash_times = deque(maxlen=10)
        
        # 性能统计
        self.cpu_percent = 0.0
        self.memory_mb = 0.0
        self._ps_process: Optional[psutil.Process] = None
        
        # 日志缓冲区与广播监听器
        self.log_buffer = deque(maxlen=2000)
        self.log_subscribers: List[asyncio.Queue] = []
        self._reader_thread: Optional[threading.Thread] = None

    def to_dict(self) -> dict:
        uptime = 0
        if self.started_at and self.status in ("running", "external"):
            uptime = int(time.time() - self.started_at)
            
        return {
            "id": self.id,
            "name": self.name,
            "cmd": self.cmd,
            "args": self.args,
            "cwd": self.cwd,
            "web_url": self.web_url,
            "web_username": self.web_username,
            "web_password": self.web_password,
            "web_auto_login": self.web_auto_login,
            "auto_start": self.auto_start,
            "auto_restart": self.auto_restart,
            "start_delay": self.start_delay,
            "restart_delay": self.restart_delay,
            "env": self.env,
            "status": self.status,
            "is_external": self.is_external,
            "pid": self.pid,
            "cpu_percent": self.cpu_percent,
            "memory_mb": round(self.memory_mb, 1),
            "uptime_seconds": uptime,
            "started_at": datetime.fromtimestamp(self.started_at).strftime("%Y-%m-%d %H:%M:%S") if self.started_at else None,
            "restart_count": self.restart_count
        }

    def append_log(self, text: str):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = f"[{timestamp}] {text}"
        self.log_buffer.append(entry)
        
        # 异步广播给当前连接的 WebSocket
        for q in list(self.log_subscribers):
            try:
                q.put_nowait(entry)
            except Exception:
                pass
                
        # 写入磁盘日志
        try:
            log_file = os.path.join(LOGS_DIR, f"{self.id}.log")
            with open(log_file, "a", encoding="utf-8", errors="replace") as f:
                f.write(entry + "\n")
        except Exception:
            pass

    def _stream_reader(self, pipe):
        """流读取线程，同时支持 GBK / UTF-8 自适应解码"""
        while True:
            if not self.process:
                break
            line_bytes = pipe.readline()
            if not line_bytes:
                break
            
            # 尝试 utf-8，失败则回退 gbk
            try:
                text = line_bytes.decode("utf-8")
            except UnicodeDecodeError:
                try:
                    text = line_bytes.decode("gbk", errors="replace")
                except Exception:
                    text = line_bytes.decode("utf-8", errors="replace")
                    
            text = text.rstrip("\r\n")
            if text:
                self.append_log(text)

    def _resolve_command_info(self):
        """解析规范化的命令、目标可执行路径、工作目录与参数列表"""
        work_dir = self.cwd.strip() if self.cwd.strip() else None
        raw_cmd = self.cmd.strip().strip('"').strip("'")

        if not work_dir and os.path.isfile(raw_cmd):
            work_dir = os.path.dirname(os.path.abspath(raw_cmd))

        target_exe = raw_cmd
        if work_dir and not os.path.isabs(target_exe):
            candidate = os.path.join(work_dir, target_exe)
            if os.path.isfile(candidate):
                target_exe = candidate

        args_list = []
        if self.args.strip():
            try:
                args_list = shlex.split(self.args.strip(), posix=False)
            except Exception:
                args_list = self.args.strip().split()

        return raw_cmd, target_exe, work_dir, args_list

    @staticmethod
    def _norm_fs_path(path_str: Optional[str]) -> str:
        if not path_str:
            return ""
        try:
            return os.path.normcase(os.path.abspath(path_str.strip().strip('"').strip("'")))
        except Exception:
            return path_str.strip().lower()

    def match_external_process(self, proc_snapshots: List[dict]) -> Optional[dict]:
        """根据配置命令、脚本入口与工作目录精准匹配已在系统外部运行的同服务进程"""
        if not proc_snapshots or not self.cmd.strip():
            return None

        raw_cmd, target_exe, work_dir, args_list = self._resolve_command_info()
        norm_work_dir = self._norm_fs_path(work_dir) if work_dir else ""
        cmd_base = os.path.basename(target_exe or raw_cmd).lower()

        python_family = {"python", "python.exe", "pythonw", "pythonw.exe", "py", "py.exe"}
        node_family = {"node", "node.exe"}

        family = None
        if cmd_base in python_family:
            family = python_family
        elif cmd_base in node_family:
            family = node_family

        # 排除当前 WinPulse 自身及已被其他托管项关联的 PID
        excluded_pids = {os.getpid()}
        for other in self.manager.processes.values():
            if other is not self and other.pid:
                excluded_pids.add(other.pid)

        if family is not None:
            # 提取入口脚本（跳过 -u 等参数标志）
            entry_arg = ""
            skip_next = False
            for a in args_list:
                a_clean = a.strip().strip('"').strip("'")
                if skip_next:
                    skip_next = False
                    continue
                if a_clean in ("-m", "-c", "-r", "--require"):
                    skip_next = True
                    continue
                if a_clean.startswith("-"):
                    continue
                entry_arg = a_clean
                break

            if not entry_arg:
                return None

            entry_rel = entry_arg.replace("\\", "/").lstrip("./").lower()
            entry_base = os.path.basename(entry_rel)
            expected_script = self._norm_fs_path(os.path.join(work_dir, entry_arg)) if work_dir else ""

            for snap in proc_snapshots:
                if snap["pid"] in excluded_pids:
                    continue
                pname = (snap.get("name") or "").lower()
                exe_base = os.path.basename(snap.get("exe") or "").lower()
                if pname not in family and exe_base not in family:
                    continue

                cmdline = snap.get("cmdline") or []
                if len(cmdline) < 2:
                    continue

                snap_cwd = self._norm_fs_path(snap.get("cwd"))
                script_matched = False
                abs_matched = False

                for arg in cmdline[1:]:
                    arg_clean = (arg or "").strip().strip('"').strip("'")
                    if not arg_clean or arg_clean.startswith("-"):
                        continue
                    if expected_script and os.path.isabs(arg_clean) and self._norm_fs_path(arg_clean) == expected_script:
                        script_matched = True
                        abs_matched = True
                        break
                    arg_rel = arg_clean.replace("\\", "/").lstrip("./").lower()
                    if arg_rel == entry_rel or os.path.basename(arg_rel) == entry_base:
                        script_matched = True
                        break

                if not script_matched:
                    continue

                if abs_matched:
                    return snap

                if norm_work_dir:
                    if snap_cwd and snap_cwd == norm_work_dir:
                        return snap
                else:
                    return snap
            return None

        # 独立可执行文件或脚本（如 Kavita.exe、frpc.exe）
        target_is_abs = os.path.isabs(target_exe) and os.path.exists(target_exe)
        norm_target_exe = self._norm_fs_path(target_exe) if target_is_abs else ""
        target_base = os.path.basename(target_exe or raw_cmd).lower()

        for snap in proc_snapshots:
            if snap["pid"] in excluded_pids:
                continue
            snap_exe_norm = self._norm_fs_path(snap.get("exe"))
            snap_name = (snap.get("name") or "").lower()
            snap_cwd = self._norm_fs_path(snap.get("cwd"))

            if norm_target_exe:
                if snap_exe_norm == norm_target_exe:
                    return snap
                # 处理 .bat / .cmd 包装进程
                if target_base.endswith((".bat", ".cmd")):
                    cmdline = snap.get("cmdline") or []
                    if any(target_base in (c or "").lower() for c in cmdline):
                        if not norm_work_dir or not snap_cwd or snap_cwd == norm_work_dir:
                            return snap
            else:
                if snap_name == target_base or os.path.basename(snap_exe_norm) == target_base:
                    if norm_work_dir:
                        if snap_cwd and snap_cwd == norm_work_dir:
                            return snap
                    else:
                        return snap
        return None

    def _terminate_pid_tree(self, pid: int):
        """递归优雅结束指定 PID 的整个进程树"""
        if not pid:
            return
        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            for child in children:
                try:
                    child.terminate()
                except psutil.NoSuchProcess:
                    pass
            parent.terminate()

            gone, alive = psutil.wait_procs(children + [parent], timeout=2.0)
            for p in alive:
                try:
                    p.kill()
                except psutil.NoSuchProcess:
                    pass
        except psutil.NoSuchProcess:
            pass
        except Exception as e:
            self.append_log(f"停止进程时警告: {e}")

    def start(self):
        if self.status in ["running", "starting"]:
            return

        self.manual_stopped = False
        self._crash_times.clear()

        # 启动前若发现外部已有同服务进程运行，先结束旧进程再由 WinPulse 接管启动，防止端口冲突
        ext_pid = self.pid if (self.status == "external" and self.pid) else None
        if not ext_pid:
            ext_snap = self.match_external_process(self.manager._collect_process_snapshots())
            if ext_snap:
                ext_pid = ext_snap["pid"]

        if ext_pid:
            self.append_log(f"检测到外部已运行同服务进程 (PID: {ext_pid})，正在结束旧进程并重新接管启动...")
            self._terminate_pid_tree(ext_pid)
            time.sleep(0.4)
            self.is_external = False
            self.pid = None
            self._ps_process = None

        self.status = "starting"
        self.is_external = False
        self.append_log(f"--- 正在启动 [{self.name}] ---")

        raw_cmd, target_exe, work_dir, args_list = self._resolve_command_info()

        # 环境变量
        proc_env = os.environ.copy()
        proc_env.update(self.env)

        # 智能选择执行方式：可执行文件优先使用 Win32 原生列表（避免 cmd.exe 空格与括号断句 bug）
        use_shell = False
        if os.path.isfile(target_exe):
            proc_cmd = [target_exe] + args_list
        else:
            resolved_which = shutil.which(target_exe, path=proc_env.get("PATH"))
            if resolved_which:
                proc_cmd = [resolved_which] + args_list
            else:
                use_shell = True
                safe_cmd = f'"{raw_cmd}"' if (" " in raw_cmd and not raw_cmd.startswith('"')) else raw_cmd
                proc_cmd = f'{safe_cmd} {self.args.strip()}'.strip()
        
        try:
            # 隐藏控制台窗口并作为独立进程组运行
            creationflags = 0
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                
            self.process = subprocess.Popen(
                proc_cmd,
                shell=use_shell,
                cwd=work_dir,
                env=proc_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=creationflags
            )
            self.pid = self.process.pid
            self.started_at = time.time()
            self.status = "running"
            self.is_external = False
            try:
                self._ps_process = psutil.Process(self.pid)
            except Exception:
                self._ps_process = None
                
            self.append_log(f"进程已启动, PID: {self.pid}")
            
            # 开启输出读取线程
            self._reader_thread = threading.Thread(
                target=self._stream_reader,
                args=(self.process.stdout,),
                daemon=True
            )
            self._reader_thread.start()
            
        except Exception as e:
            self.status = "crashed"
            self.append_log(f"启动失败: {str(e)}")
            self.process = None
            self.pid = None

    def stop(self):
        self.manual_stopped = True
        was_external = (self.status == "external" or self.is_external)
        self.status = "stopping"
        self.append_log(f"--- 正在停止 [{self.name}]" + (" (外部进程) ---" if was_external else " ---"))
        
        if self.pid:
            self._terminate_pid_tree(self.pid)
            if self.process:
                try:
                    if self.process.poll() is None:
                        self.process.kill()
                except Exception:
                    pass
                    
        self.status = "stopped"
        self.is_external = False
        self.process = None
        self.pid = None
        self._ps_process = None
        self.cpu_percent = 0.0
        self.memory_mb = 0.0
        self.append_log(f"已停止")

    def restart(self):
        self.stop()
        time.sleep(1)
        self.start()

    def _sample_pid_tree(self, pid: int) -> bool:
        """采样指定 PID 及其子进程树的 CPU 与内存；返回进程是否仍存活"""
        try:
            if not self._ps_process or self._ps_process.pid != pid:
                self._ps_process = psutil.Process(pid)
            if not self._ps_process.is_running() or self._ps_process.status() == psutil.STATUS_ZOMBIE:
                return False

            total_mem = 0
            total_cpu = 0.0
            procs = [self._ps_process] + self._ps_process.children(recursive=True)
            for p in procs:
                try:
                    total_mem += p.memory_info().rss
                    total_cpu += p.cpu_percent(interval=None)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            self.memory_mb = total_mem / (1024 * 1024)
            self.cpu_percent = round(total_cpu, 1)
            return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def update_stats(self, proc_snapshots: Optional[List[dict]] = None):
        """刷新 CPU 与内存占用，检测托管进程存活及外部已有进程"""
        if self.status == "running" and self.process:
            poll = self.process.poll()
            if poll is not None:
                exit_code = poll
                self.append_log(f"进程退出, 返回码: {exit_code}")
                self.process = None
                self.pid = None
                self._ps_process = None
                self.cpu_percent = 0.0
                self.memory_mb = 0.0
                self.is_external = False

                if self.manual_stopped:
                    self.status = "stopped"
                else:
                    self.status = "crashed" if exit_code != 0 else "stopped"
                    if self.auto_restart and not self.manual_stopped:
                        now = time.time()
                        self._crash_times.append(now)
                        recent_crashes = [t for t in self._crash_times if now - t <= 60]
                        if len(recent_crashes) >= 5:
                            self.status = "crashed"
                            self.append_log("[熔断保护] 60秒内连续异常退出 5 次，已暂停自动重启，请检查日志或端口占用后手动启动")
                        else:
                            self.restart_count += 1
                            self.append_log(f"将在 {self.restart_delay} 秒后自动尝试重新拉起 (第 {self.restart_count} 次)")
                            threading.Thread(target=self._delayed_restart, daemon=True).start()
                return

            if self.pid:
                self._sample_pid_tree(self.pid)
            return

        # 外部运行进程检测与状态维护
        if self.status == "external" and self.pid:
            if self._sample_pid_tree(self.pid):
                return
            # 外部进程已退出
            self.status = "stopped"
            self.is_external = False
            self.pid = None
            self.started_at = None
            self._ps_process = None
            self.cpu_percent = 0.0
            self.memory_mb = 0.0

        if self.status == "stopped" and proc_snapshots is not None and not self.manual_stopped:
            matched = self.match_external_process(proc_snapshots)
            if matched:
                self.status = "external"
                self.is_external = True
                self.pid = matched["pid"]
                self.started_at = matched.get("create_time") or time.time()
                self._sample_pid_tree(self.pid)
            return

        # 若用户手动停止过，当外部又重新启动起来时也允许重新识别（仅在有快照且匹配时）
        if self.status == "stopped" and self.manual_stopped and proc_snapshots is not None:
            matched = self.match_external_process(proc_snapshots)
            if matched:
                self.manual_stopped = False
                self.status = "external"
                self.is_external = True
                self.pid = matched["pid"]
                self.started_at = matched.get("create_time") or time.time()
                self._sample_pid_tree(self.pid)

    def _delayed_restart(self):
        time.sleep(self.restart_delay)
        if self.status != "running" and not self.manual_stopped:
            self.start()


class ProcessManager:
    def __init__(self):
        self.processes: Dict[str, ManagedProcess] = {}
        self.settings: dict = {
            "port": 18800,
            "host": "127.0.0.1",
            "autostart_with_windows": True,
            "tray_notification": True
        }
        self.load_config()
        self._monitor_running = True
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()

    def load_config(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.settings.update(data.get("settings", {}))
                    for pcfg in data.get("programs", []):
                        proc = ManagedProcess(pcfg, self)
                        self.processes[proc.id] = proc
            except Exception as e:
                print(f"Error loading config.json: {e}")
        else:
            # 默认带入用户提到的常用预设模板，方便直接填路径开箱即用
            sample_programs = [
                {
                    "id": "kavita",
                    "name": "Kavita 漫画阅读器",
                    "cmd": "kavita.exe",
                    "args": "",
                    "cwd": "",
                    "auto_start": False,
                    "auto_restart": True,
                    "start_delay": 0
                },
                {
                    "id": "frp",
                    "name": "FRP 内网穿透客户端",
                    "cmd": "frpc.exe",
                    "args": "-c frpc.ini",
                    "cwd": "",
                    "auto_start": False,
                    "auto_restart": True,
                    "start_delay": 5
                },
                {
                    "id": "sonwluma",
                    "name": "Sonwluma 服务",
                    "cmd": "run.bat",
                    "args": "",
                    "cwd": "",
                    "auto_start": False,
                    "auto_restart": True,
                    "start_delay": 0
                },
                {
                    "id": "qq_bridge",
                    "name": "QQ 桥接服务",
                    "cmd": "node index.js",
                    "args": "",
                    "cwd": "",
                    "auto_start": False,
                    "auto_restart": True,
                    "start_delay": 2
                }
            ]
            for pcfg in sample_programs:
                proc = ManagedProcess(pcfg, self)
                self.processes[proc.id] = proc
            self.save_config()

    def save_config(self):
        data = {
            "settings": self.settings,
            "programs": [
                {
                    "id": p.id,
                    "name": p.name,
                    "cmd": p.cmd,
                    "args": p.args,
                    "cwd": p.cwd,
                    "web_url": p.web_url,
                    "web_username": p.web_username,
                    "web_password": p.web_password,
                    "web_auto_login": p.web_auto_login,
                    "auto_start": p.auto_start,
                    "auto_restart": p.auto_restart,
                    "start_delay": p.start_delay,
                    "restart_delay": p.restart_delay,
                    "env": p.env
                }
                for p in self.processes.values()
            ]
        }
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _collect_process_snapshots(self) -> List[dict]:
        """一次性采集轻量进程快照供外部进程匹配复用"""
        snapshots = []
        for p in psutil.process_iter(["pid", "name", "exe", "cmdline", "create_time"]):
            try:
                info = p.info
                try:
                    cwd = p.cwd()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    cwd = ""
                snapshots.append({
                    "pid": info["pid"],
                    "name": info.get("name") or "",
                    "exe": info.get("exe") or "",
                    "cmdline": info.get("cmdline") or [],
                    "create_time": info.get("create_time"),
                    "cwd": cwd,
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        return snapshots

    def add_process(self, config: dict) -> ManagedProcess:
        proc = ManagedProcess(config, self)
        self.processes[proc.id] = proc
        self.save_config()
        try:
            proc.update_stats(self._collect_process_snapshots())
        except Exception:
            pass
        return proc

    def update_process(self, proc_id: str, config: dict) -> Optional[ManagedProcess]:
        if proc_id not in self.processes:
            return None
        proc = self.processes[proc_id]
        proc.name = config.get("name", proc.name)
        proc.cmd = config.get("cmd", proc.cmd)
        proc.args = config.get("args", proc.args)
        proc.cwd = config.get("cwd", proc.cwd)
        proc.web_url = config.get("web_url", proc.web_url)
        proc.web_username = config.get("web_username", proc.web_username)
        proc.web_password = config.get("web_password", proc.web_password)
        proc.web_auto_login = config.get("web_auto_login", proc.web_auto_login)
        proc.auto_start = config.get("auto_start", proc.auto_start)
        proc.auto_restart = config.get("auto_restart", proc.auto_restart)
        proc.start_delay = config.get("start_delay", proc.start_delay)
        proc.restart_delay = config.get("restart_delay", proc.restart_delay)
        if "env" in config:
            proc.env = config["env"]
        self.save_config()
        try:
            proc.update_stats(self._collect_process_snapshots())
        except Exception:
            pass
        return proc

    def delete_process(self, proc_id: str) -> bool:
        if proc_id not in self.processes:
            return False
        proc = self.processes[proc_id]
        if proc.status in ("running", "external"):
            proc.stop()
        del self.processes[proc_id]
        self.save_config()
        return True

    def start_all(self):
        for proc in self.processes.values():
            if proc.status not in ("running", "external"):
                if proc.start_delay > 0:
                    threading.Thread(
                        target=self._delayed_start,
                        args=(proc, proc.start_delay),
                        daemon=True
                    ).start()
                else:
                    proc.start()

    def _delayed_start(self, proc: ManagedProcess, delay: int):
        time.sleep(delay)
        proc.start()

    def stop_all(self):
        for proc in self.processes.values():
            if proc.status in ("running", "external"):
                proc.stop()

    def start_autostart_programs(self):
        """开机拉起勾选了 auto_start 的程序"""
        for proc in self.processes.values():
            if proc.auto_start:
                if proc.start_delay > 0:
                    threading.Thread(
                        target=self._delayed_start,
                        args=(proc, proc.start_delay),
                        daemon=True
                    ).start()
                else:
                    proc.start()

    def _monitor_loop(self):
        """定期采样各进程状态，并周期性扫描外部已运行进程"""
        tick = 0
        while self._monitor_running:
            snapshots = None
            need_scan = (tick % 3 == 0) and any(
                p.status in ("stopped", "external") for p in self.processes.values()
            )
            if need_scan:
                try:
                    snapshots = self._collect_process_snapshots()
                except Exception:
                    snapshots = None
            for proc in list(self.processes.values()):
                proc.update_stats(snapshots)
            tick += 1
            time.sleep(1.5)


manager = ProcessManager()
