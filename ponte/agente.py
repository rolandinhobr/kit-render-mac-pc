#!/usr/bin/env python3
"""Agente da Ponte no PC (Windows). Só biblioteca padrão.

Recebe ordens do `pc` do Mac pela rede local: estado da máquina (CPU, GPU, VRAM), hardware, rodar comando,
acompanhar log, cancelar, receber e devolver arquivos. Toda rota pede o cabeçalho X-Token.

Uso: python agente.py [--porta 17851]   (o token mora em token.txt, ao lado deste arquivo)
Também roda em macOS/Linux (útil para testar), com bash no lugar do PowerShell.
"""
import ctypes
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSAO = "1.0"
AQUI = Path(__file__).resolve().parent
WIN = os.name == "nt"
AREA = Path(os.environ.get("PONTEKIT_AREA") or (AQUI / "area"))
JOBS_DIR = AQUI / "jobs"
PAUSA = AQUI / "pausado"
TOKEN = (AQUI / "token.txt").read_text().strip() if (AQUI / "token.txt").exists() else os.environ.get("PONTEKIT_TOKEN", "")
if (AQUI / "ffmpeg_dir.txt").exists():  # o instalador grava onde o winget pôs o FFmpeg
    os.environ["PATH"] = (AQUI / "ffmpeg_dir.txt").read_text().strip() + os.pathsep + os.environ.get("PATH", "")
for d in (AREA, JOBS_DIR):
    d.mkdir(parents=True, exist_ok=True)

JOBS = {}  # id -> {"proc", "meta"}
TRAVA = threading.Lock()


def rodar(args, timeout=8):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                              creationflags=0x08000000 if WIN else 0).stdout  # CREATE_NO_WINDOW
    except Exception:
        return ""


# ---------- medição ----------
def _tempos_cpu():
    if WIN:
        ft = [ctypes.c_ulonglong() for _ in range(3)]
        ctypes.windll.kernel32.GetSystemTimes(*[ctypes.byref(x) for x in ft])
        ocioso, kernel, usuario = (x.value for x in ft)
        return ocioso, kernel + usuario  # kernel já inclui o ocioso
    if sys.platform.startswith("linux"):
        v = [int(x) for x in open("/proc/stat").readline().split()[1:]]
        return v[3], sum(v)
    return None


def cpu_pct():
    a = _tempos_cpu()
    if a is None:  # macOS (teste): carga média por núcleo
        return round(min(100.0, os.getloadavg()[0] / (os.cpu_count() or 1) * 100), 1)
    time.sleep(0.5)
    b = _tempos_cpu()
    total = b[1] - a[1]
    return round(100 * (1 - (b[0] - a[0]) / total), 1) if total else 0.0


def gpus():
    exe = shutil.which("nvidia-smi") or (r"C:\Windows\System32\nvidia-smi.exe" if WIN and Path(r"C:\Windows\System32\nvidia-smi.exe").exists() else None)
    if not exe:
        return []
    out = rodar([exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,driver_version",
                 "--format=csv,noheader,nounits"])
    lista = []
    for linha in out.strip().splitlines():
        p = [x.strip() for x in linha.split(",")]
        if len(p) >= 5:
            try:
                lista.append({"nome": p[0], "uso": float(p[1]), "vram_usada_mb": float(p[2]),
                              "vram_total_mb": float(p[3]), "driver": p[4]})
            except ValueError:
                pass
    return lista


def ram_gb():
    if WIN:
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong), ("c", ctypes.c_ulonglong),
                        ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return round(m.ullTotalPhys / 2**30, 1), round(m.ullAvailPhys / 2**30, 1)
    return None, None


def ativos():
    with TRAVA:
        return sum(1 for j in JOBS.values() if j["proc"].poll() is None)


def estado():
    g = gpus()
    total, livre = ram_gb()
    return {
        "maquina": {"cpu": cpu_pct(), "gpu": g[0] if g else {}, "gpus": g, "ram_total_gb": total, "ram_livre_gb": livre},
        "pausado": PAUSA.exists(), "rodando": ativos(), "na_fila": 0,
        "disco_livre_gb": round(shutil.disk_usage(AREA).free / 2**30, 1), "nome": socket.gethostname(),
    }


def ffmpeg_encoders():
    out = rodar(["ffmpeg", "-hide_banner", "-encoders"], 15)
    return sorted({l.split()[1] for l in out.splitlines()
                   if any(k in l for k in ("nvenc", "qsv", "amf", "videotoolbox", "vulkan", "libx264", "libx265", "prores"))
                   and len(l.split()) > 1})


def hardware():
    h = {"hostname": socket.gethostname(), "so": platform.platform(), "python": platform.python_version(),
         "nucleos_logicos": os.cpu_count(), "gpus": gpus(), "ffmpeg": shutil.which("ffmpeg"),
         "ffmpeg_versao": rodar(["ffmpeg", "-version"]).splitlines()[:1], "encoders": ffmpeg_encoders(),
         "area": str(AREA), "disco_area_livre_gb": round(shutil.disk_usage(AREA).free / 2**30, 1)}
    h["ram_total_gb"], _ = ram_gb()
    if WIN:
        ps = ("$c=Get-CimInstance Win32_Processor | Select-Object -First 1; "
              "$v=Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name + ' | driver ' + $_.DriverVersion }; "
              "[pscustomobject]@{cpu=$c.Name; nucleos=$c.NumberOfCores; videos=@($v)} | ConvertTo-Json -Compress")
        try:
            extra = json.loads(rodar(["powershell", "-NoProfile", "-Command", ps], 30) or "{}")
            h["cpu"], h["nucleos_fisicos"], h["placas_de_video"] = extra.get("cpu"), extra.get("nucleos"), extra.get("videos")
        except ValueError:
            pass
        h["hwaccels"] = rodar(["ffmpeg", "-hide_banner", "-hwaccels"], 15).split()[3:]
    else:
        h["cpu"] = platform.processor()
    return h


# ---------- jobs ----------
def shell_de(cmd):
    if WIN:
        exe = shutil.which("pwsh") or "powershell"
        import base64  # -EncodedCommand: aspas e caminhos com espaço chegam intactos
        cod = base64.b64encode(("$ProgressPreference='SilentlyContinue'; " + cmd).encode("utf-16-le")).decode()
        return [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", cod]
    return ["bash", "-c", cmd]


def novo_job(cmd, cwd=None, nome="job", env=None):
    jid = time.strftime("%m%d-%H%M%S-") + os.urandom(2).hex()
    log = JOBS_DIR / f"{jid}.log"
    pasta = Path(cwd) if cwd else AREA
    if not pasta.is_absolute():
        pasta = AREA / pasta
    pasta.mkdir(parents=True, exist_ok=True)
    e = dict(os.environ)
    e.update(env or {})
    f = open(log, "wb")
    proc = subprocess.Popen(shell_de(cmd), cwd=str(pasta), stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            env=e, creationflags=0x08000000 if WIN else 0)
    meta = {"id": jid, "nome": nome, "cmd": cmd, "cwd": str(pasta), "inicio": time.time(), "log": str(log)}
    with TRAVA:
        JOBS[jid] = {"proc": proc, "meta": meta, "arq": f}
    return meta


def info_job(jid):
    j = JOBS.get(jid)
    if not j:
        return None
    rc = j["proc"].poll()
    m = dict(j["meta"])
    if rc is not None and "fim" not in j["meta"]:
        j["meta"]["fim"] = time.time()
        j["arq"].close()
    m["fim"] = j["meta"].get("fim")
    m["estado"] = "rodando" if rc is None else ("ok" if rc == 0 else "erro")
    m["rc"] = rc
    m["segundos"] = int((m["fim"] or time.time()) - m["inicio"])
    return m


def cancelar(jid):
    j = JOBS.get(jid)
    if not j or j["proc"].poll() is not None:
        return False
    if WIN:
        rodar(["taskkill", "/T", "/F", "/PID", str(j["proc"].pid)])
    else:
        j["proc"].kill()
    return True


def caminho_area(rel):
    p = (AREA / rel).resolve()
    if AREA.resolve() not in p.parents and p != AREA.resolve():
        raise ValueError("fora da area")
    return p


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _ok(self):
        if TOKEN and self.headers.get("X-Token") != TOKEN:
            self._json({"erro": "token"}, 401)
            return False
        return True

    def _q(self):
        u = urllib.parse.urlparse(self.path)
        return u.path, {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}

    def _corpo(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        rota, q = self._q()
        if rota == "/saude":
            return self._json({"ok": True, "versao": VERSAO, "nome": socket.gethostname(), "token_ok": self.headers.get("X-Token") == TOKEN})
        if not self._ok():
            return
        if rota == "/estado":
            return self._json(estado())
        if rota == "/hardware":
            return self._json(hardware())
        if rota == "/jobs":
            with TRAVA:
                ids = list(JOBS)
            lista = sorted((info_job(i) for i in ids), key=lambda m: -m["inicio"])
            return self._json(lista[: int(q.get("n", 40))])
        if rota == "/job":
            m = info_job(q.get("id", ""))
            return self._json(m or {"erro": "sem job"}, 200 if m else 404)
        if rota == "/log":
            m = info_job(q.get("id", ""))
            if not m:
                return self._json({"erro": "sem job"}, 404)
            dados = Path(m["log"]).read_bytes()[int(q.get("desde", 0)):]
            return self._json({"texto": dados.decode("utf-8", "replace"), "fim": int(q.get("desde", 0)) + len(dados), "estado": m["estado"], "rc": m["rc"]})
        if rota == "/arquivo":
            try:
                p = caminho_area(q["caminho"])
            except (KeyError, ValueError):
                return self._json({"erro": "caminho"}, 400)
            if not p.is_file():
                return self._json({"erro": "nao existe"}, 404)
            self.send_response(200)
            self.send_header("Content-Length", str(p.stat().st_size))
            self.end_headers()
            with open(p, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 4 << 20)
            return
        self._json({"erro": "rota"}, 404)

    def do_PUT(self):
        rota, q = self._q()
        if not self._ok():
            return
        if rota != "/arquivo":
            return self._json({"erro": "rota"}, 404)
        try:
            p = caminho_area(q["caminho"])
        except (KeyError, ValueError):
            return self._json({"erro": "caminho"}, 400)
        p.parent.mkdir(parents=True, exist_ok=True)
        falta = int(self.headers.get("Content-Length") or 0)
        tmp = p.with_name(p.name + ".parcial")
        with open(tmp, "wb") as f:
            while falta > 0:
                b = self.rfile.read(min(falta, 4 << 20))
                if not b:
                    break
                f.write(b)
                falta -= len(b)
        if falta:
            return self._json({"erro": "incompleto"}, 400)
        os.replace(tmp, p)
        self._json({"ok": True, "caminho": str(p)})

    def do_POST(self):
        rota, _ = self._q()
        if not self._ok():
            return
        d = self._corpo()
        if rota == "/roda":
            return self._json(novo_job(d["cmd"], d.get("cwd"), d.get("nome", "job"), d.get("env")))
        if rota == "/cancela":
            return self._json({"ok": cancelar(d.get("id", ""))})
        if rota == "/pausa":
            PAUSA.write_text("1") if d.get("pausar", True) else PAUSA.unlink(missing_ok=True)
            return self._json({"pausado": PAUSA.exists()})
        if rota == "/apaga":  # só dentro da área
            try:
                p = caminho_area(d["caminho"])
            except (KeyError, ValueError):
                return self._json({"erro": "caminho"}, 400)
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            elif p.exists():
                p.unlink()
            return self._json({"ok": True})
        self._json({"erro": "rota"}, 404)


def main():
    porta = int(sys.argv[sys.argv.index("--porta") + 1]) if "--porta" in sys.argv else 17851
    srv = ThreadingHTTPServer(("0.0.0.0", porta), H)
    print(f"agente da Ponte na porta {porta}, area {AREA}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
