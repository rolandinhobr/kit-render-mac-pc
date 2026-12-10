#!/usr/bin/env python3
"""pc: a Ponte Mac <-> PC do kit de render. Só biblioteca padrão.

Mede o Mac e o(s) PC(s), decide onde cada tarefa roda (PC primeiro, GPU sempre), manda comandos ao agente do PC,
divide render em pedaços entre as máquinas e alimenta a faixa de processamento (mod `processamento`).

Comandos principais:
  pc conectar <ip> <token> [--nome pc]     cadastra o PC (o instalador do PC imprime ip e token)
  pc estado [--json] [--leve]               carga de cada máquina
  pc hardware [--md arquivo]                analisa o hardware das máquinas
  pc teste-gpu [--clip arquivo]             teste curto GPU x CPU em cada máquina e grava o veredito
  pc onde <tipo> [--lote N] [--json]        onde rodar (pc / mac), e a divisão de um lote
  pc roda [--pc NOME | --mac] [--nome N] [--cwd D] [--espera] -- <comando>
  pc reparte --item A --item B ... [--mac '<cmd bash>'] [--espera] -- '<cmd PowerShell com {item}>'
  pc divide <entrada> <saida> [--codec h264|hevc|prores] [--bitrate 40M] [--10bit]   render dividido
  pc jobs [-n 40] | pc log ID | pc espera ID... | pc cancela ID
  pc envia <arquivo> [--para pasta] | pc traz <caminho no PC> <destino>
"""
import argparse
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

CONFIG = Path(os.environ.get("PONTEKIT_CONFIG") or Path.home() / ".config" / "ponte-kit" / "config.json")
ESTADO_DIR = Path.home() / ".local" / "state" / "ponte-kit"
JOBS_MAC = ESTADO_DIR / "jobs-mac"
PADRAO = {
    "pcs": {},            # nome -> {"host", "porta", "token"}
    "ordem": [],          # prioridade dos PCs (o primeiro é o principal)
    "teto_mac": 70,       # com o dono usando o Mac, ele não pega trabalho acima disto (% de CPU/GPU)
    "pc_cheio": 90,       # acima disto de GPU o PC não recebe mais trabalho de GPU
    "pc_vram_min_mb": 1500,
    "veredito": {},       # do pc teste-gpu: máquina -> encoders e velocidades
}
AQUI = Path(__file__).resolve().parent
FF = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FP = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


# ---------------- config ----------------
def cfg():
    c = dict(PADRAO)
    if CONFIG.exists():
        c.update(json.loads(CONFIG.read_text()))
    return c


def salvar(c):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, indent=2, ensure_ascii=False))
    os.replace(tmp, CONFIG)


def ordem_pcs(c):
    return [n for n in c.get("ordem", []) if n in c["pcs"]] + [n for n in c["pcs"] if n not in c.get("ordem", [])]


def principal(c):
    o = ordem_pcs(c)
    return o[0] if o else None


def morrer(msg, code=1):
    print(msg, file=sys.stderr)
    sys.exit(code)


# ---------------- rede ----------------
def chamar(c, nome, metodo, rota, dados=None, timeout=10, cru=False, corpo=None):
    p = c["pcs"][nome]
    url = f"http://{p['host']}:{p.get('porta', 17851)}{rota}"
    hdr = {"X-Token": p.get("token", "")}
    data = None
    if dados is not None:
        data = json.dumps(dados).encode()
        hdr["Content-Type"] = "application/json"
    if corpo is not None:
        data = corpo
    req = urllib.request.Request(url, data=data, headers=hdr, method=metodo)
    r = urllib.request.urlopen(req, timeout=timeout)
    if cru:
        return r  # quem chamou lê e fecha
    with r:
        return json.loads(r.read() or b"{}")


def online(c, nome, timeout=1.5):
    try:
        return chamar(c, nome, "GET", "/saude", timeout=timeout).get("token_ok", False)
    except Exception:
        return False


def enviar_arquivo(c, nome, local, rel):
    local = Path(local)
    tam = local.stat().st_size
    p = c["pcs"][nome]
    url = f"http://{p['host']}:{p.get('porta', 17851)}/arquivo?caminho={urllib.parse.quote(rel)}"
    with open(local, "rb") as f:
        req = urllib.request.Request(url, data=f, method="PUT",
                                     headers={"X-Token": p.get("token", ""), "Content-Length": str(tam)})
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read())["caminho"]


def baixar_arquivo(c, nome, rel, destino):
    r = chamar(c, nome, "GET", "/arquivo?caminho=" + urllib.parse.quote(rel), timeout=600, cru=True)
    tmp = Path(str(destino) + ".parcial")
    with r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 4 << 20)
    os.replace(tmp, destino)


# ---------------- medição do Mac ----------------
def _rodar(args, timeout=8):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def _ticks_cpu():
    import ctypes
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    lib.mach_host_self.restype = ctypes.c_uint
    info, n = (ctypes.c_uint * 4)(), ctypes.c_uint(4)
    if lib.host_statistics(lib.mach_host_self(), 3, info, ctypes.byref(n)) != 0:
        return None
    return list(info)


def estado_mac():
    d = {}
    a = _ticks_cpu()
    time.sleep(1)
    b = _ticks_cpu()
    media = min(100.0, os.getloadavg()[0] / (os.cpu_count() or 1) * 100)
    delta = [(y - x) % 2**32 for x, y in zip(a, b)] if a and b else []
    d["cpu"] = round((100 * (1 - delta[2] / sum(delta)) + media) / 2, 1) if sum(delta) else round(media, 1)
    g = re.findall(r'"Device Utilization %"=(\d+)', _rodar(["/usr/sbin/ioreg", "-r", "-c", "IOAccelerator", "-d", "1"]))
    d["gpu"] = max(int(x) for x in g) if g else None
    m = re.search(r"free percentage: (\d+)%", _rodar(["/usr/bin/memory_pressure", "-Q"]))
    d["mem_livre"] = int(m.group(1)) if m else None
    m = re.search(r'"HIDIdleTime" = (\d+)', _rodar(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4"]))
    d["ocioso_s"] = int(m.group(1)) // 10**9 if m else None
    d["em_casa"] = True
    return d


def estado_pc(c, nome):
    try:
        return chamar(c, nome, "GET", "/estado", timeout=6)
    except Exception:
        return None


def estado_todos(c):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        fm = ex.submit(estado_mac)
        fp = {n: ex.submit(estado_pc, c, n) for n in ordem_pcs(c)}
        return fm.result(), {n: f.result() for n, f in fp.items()}


# ---------------- decisão ----------------
# tipos em que a GPU decide (encode, render, IA); "leve" fica no Mac (ir e voltar custa mais que rodar)
TIPOS_GPU = {"render", "encode", "4k", "422", "hevc", "av1", "prores", "ia-imagem", "ia-video", "cuda", "transcricao", "davinci"}
SO_PC = {"cuda", "av1", "ia-imagem", "ia-video", "davinci"}


def velocidade(c, maquina, tipo):
    v = c.get("veredito", {}).get(maquina, {})
    return float(v.get("fps_gpu") or v.get("fps_cpu") or (2.0 if maquina != "mac" else 1.0))


def pc_livre(c, e, gpu=True):
    if not e or e.get("pausado"):
        return False
    g = (e.get("maquina") or {}).get("gpu") or {}
    if gpu and g:
        if g.get("uso", 0) >= c["pc_cheio"]:
            return False
        if g.get("vram_total_mb") and g["vram_total_mb"] - g.get("vram_usada_mb", 0) < c["pc_vram_min_mb"]:
            return False
    return (e.get("maquina") or {}).get("cpu", 0) < 95


def carga_mac(c, m):
    teto = c["teto_mac"] if (m.get("ocioso_s") or 0) < 600 else max(c["teto_mac"], 85)
    vals = [v for v in (m.get("cpu"), m.get("gpu")) if v is not None]
    carga = max(vals) if vals else 0
    if m.get("mem_livre") is not None and m["mem_livre"] < 15:
        carga = 95
    return carga, teto


def decidir(c, tipo, lote=None):
    m, pcs = estado_todos(c)
    gpu = tipo in TIPOS_GPU
    aptos = [n for n in ordem_pcs(c) if pc_livre(c, pcs.get(n), gpu)]
    carga, teto = carga_mac(c, m)
    mac_ok = carga < teto and tipo not in SO_PC
    r = {"tipo": tipo, "mac": m, "pcs": pcs, "mac_ok": mac_ok, "pcs_aptos": aptos}
    if tipo == "leve":
        r.update(onde="mac", motivo="tarefa leve: ir e voltar custa mais que rodar")
    elif aptos:
        # PC primeiro; com o PC principal já com job, o próximo PC livre (ou o Mac)
        livres = [n for n in aptos if not pcs[n].get("rodando")]
        escolhido = (livres or aptos)[0]
        if not livres and mac_ok:
            r.update(onde="mac", motivo=f"PC ocupado ({pcs[escolhido].get('rodando')} job), Mac com folga ({carga:.0f}% < {teto}%)")
        else:
            r.update(onde="pc", pc_nome=escolhido, motivo=f"PC {escolhido} com GPU livre (prioridade do PC)")
    elif mac_ok:
        r.update(onde="mac", motivo="PC fora do ar, pausado ou cheio; Mac com folga")
    else:
        destino = principal(c) if pcs.get(principal(c) or "") else None
        r.update(onde="pc" if destino else "mac", pc_nome=destino, motivo="tudo cheio: entra na fila de quem responde")
    if lote:
        maqs = [(n, velocidade(c, n, tipo)) for n in aptos] + ([("mac", velocidade(c, "mac", tipo))] if mac_ok else [])
        if not maqs:
            maqs = [(r.get("pc_nome") or "mac", 1.0)]
        total = sum(v for _, v in maqs)
        partes, resto = {}, lote
        for n, v in maqs:
            partes[n] = int(lote * v / total)
            resto -= partes[n]
        for n, _ in maqs:  # sobra vai para o PC (prioridade)
            if resto <= 0:
                break
            partes[n] += 1
            resto -= 1
        r["lote"] = {k: v for k, v in partes.items() if v}
    return r


# ---------------- jobs no Mac ----------------
def job_mac(cmd, nome="job", cwd=None):
    JOBS_MAC.mkdir(parents=True, exist_ok=True)
    jid = "mac-" + time.strftime("%m%d-%H%M%S-") + os.urandom(2).hex()
    log = JOBS_MAC / f"{jid}.log"
    rc = JOBS_MAC / f"{jid}.rc"
    embrulho = f"{cmd}\necho $? > {sh(str(rc))}"
    p = subprocess.Popen(["nice", "-n", "10", "bash", "-c", embrulho], cwd=cwd or None, stdout=open(log, "wb"),
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    meta = {"id": jid, "nome": nome, "cmd": cmd, "pid": p.pid, "inicio": time.time(), "log": str(log), "rc": str(rc)}
    (JOBS_MAC / f"{jid}.json").write_text(json.dumps(meta))
    return meta, p


def info_mac(jid):
    f = JOBS_MAC / f"{jid}.json"
    if not f.exists():
        return None
    m = json.loads(f.read_text())
    rc = Path(m["rc"])
    if rc.exists():
        code = int((rc.read_text().strip() or "1"))
        m["estado"], m["fim"] = ("ok" if code == 0 else "erro"), rc.stat().st_mtime
    else:
        try:
            os.kill(m["pid"], 0)
            m["estado"], m["fim"] = "rodando", None
        except OSError:
            m["estado"], m["fim"] = "erro", f.stat().st_mtime
    m["segundos"] = int((m["fim"] or time.time()) - m["inicio"])
    return m


def sh(s):
    return "'" + s.replace("'", "'\\''") + "'"


# ---------------- jobs no PC ----------------
def roda_pc(c, nome, cmd, cwd=None, rotulo="job"):
    m = chamar(c, nome, "POST", "/roda", {"cmd": cmd, "cwd": cwd, "nome": rotulo})
    return f"{nome}:{m['id']}"


def separar(jid):
    if jid.startswith("mac-"):
        return "mac", jid
    nome, _, i = jid.partition(":")
    return nome, i


def info(c, jid):
    onde, i = separar(jid)
    if onde == "mac":
        return info_mac(i)
    try:
        return chamar(c, onde, "GET", "/job?id=" + i)
    except Exception:
        return None


def esperar(c, jid, mostrar=True):
    onde, i = separar(jid)
    pos = 0
    while True:
        if onde == "mac":
            m = info_mac(i)
            if mostrar:
                dados = Path(m["log"]).read_bytes()
                sys.stdout.write(dados[pos:].decode("utf-8", "replace"))
                pos = len(dados)
            if m["estado"] != "rodando":
                return m["estado"] == "ok"
        else:
            try:
                r = chamar(c, onde, "GET", f"/log?id={i}&desde={pos}", timeout=15)
            except Exception:
                time.sleep(3)
                continue
            if mostrar:
                sys.stdout.write(r["texto"])
            pos = r["fim"]
            if r["estado"] != "rodando":
                return r["estado"] == "ok"
        sys.stdout.flush()
        time.sleep(2)


# ---------------- comandos ----------------
def cmd_conectar(a):
    c = cfg()
    c["pcs"][a.nome] = {"host": a.host, "porta": a.porta, "token": a.token}
    if a.nome not in c.get("ordem", []):
        c.setdefault("ordem", []).append(a.nome)
    salvar(c)
    print(f"PC '{a.nome}' cadastrado em {a.host}:{a.porta}: " + ("respondeu com o token certo." if online(c, a.nome, 4) else
          "NÃO respondeu (agente ligado? firewall? mesmo Wi-Fi/rede?)."))


def cmd_estado(a):
    c = cfg()
    m, pcs = estado_todos(c)
    if a.json:
        print(json.dumps({"mac": m, "principal": principal(c), "pcs": pcs}, ensure_ascii=False))
        return
    print(f"Mac: CPU {m['cpu']}%  GPU {m['gpu']}%  memória livre {m['mem_livre']}%")
    if not pcs:
        print("Nenhum PC cadastrado (pc conectar <ip> <token>).")
    for n, e in pcs.items():
        if not e:
            print(f"PC {n}: fora do ar")
            continue
        g = e["maquina"].get("gpu") or {}
        print(f"PC {n}: CPU {e['maquina']['cpu']}%  GPU {g.get('uso', '—')}%  VRAM {g.get('vram_usada_mb', 0)/1024:.1f}/"
              f"{g.get('vram_total_mb', 0)/1024:.0f} GB  {e['rodando']} rodando" + ("  PAUSADO" if e.get("pausado") else ""))


def hardware_mac():
    h = {"modelo": _rodar(["sysctl", "-n", "hw.model"]).strip(), "chip": _rodar(["sysctl", "-n", "machdep.cpu.brand_string"]).strip(),
         "nucleos": os.cpu_count(), "ram_gb": round(int(_rodar(["sysctl", "-n", "hw.memsize"]).strip() or 0) / 2**30),
         "macos": _rodar(["sw_vers", "-productVersion"]).strip()}
    try:
        d = json.loads(_rodar(["system_profiler", "SPDisplaysDataType", "-json"], 30))["SPDisplaysDataType"][0]
        h["gpu"] = d.get("sppci_model")
        h["gpu_nucleos"] = d.get("sppci_cores")
    except Exception:
        pass
    h["perf_nucleos"] = _rodar(["sysctl", "-n", "hw.perflevel0.physicalcpu"]).strip()
    h["efic_nucleos"] = _rodar(["sysctl", "-n", "hw.perflevel1.physicalcpu"]).strip()
    enc = _rodar([FF, "-hide_banner", "-encoders"], 15)
    h["ffmpeg"] = FF if Path(FF).exists() else None
    h["encoders"] = sorted({l.split()[1] for l in enc.splitlines() if len(l.split()) > 1 and any(
        k in l for k in ("videotoolbox", "libx264", "libx265", "prores"))})
    h["disco_livre_gb"] = round(shutil.disk_usage(Path.home()).free / 2**30)
    return h


def cmd_hardware(a):
    c = cfg()
    tudo = {"mac": hardware_mac()}
    for n in ordem_pcs(c):
        try:
            tudo[n] = chamar(c, n, "GET", "/hardware", timeout=60)
        except Exception as e:
            tudo[n] = {"erro": f"sem resposta: {e}"}
    if a.md:
        linhas = ["# Hardware das máquinas de render", "", f"Medido em {time.strftime('%d/%m/%Y %H:%M')} pelo `pc hardware`.", ""]
        for n, h in tudo.items():
            linhas.append(f"## {'Mac (notebook)' if n == 'mac' else 'PC ' + n}")
            for k, v in h.items():
                linhas.append(f"- **{k}**: {v}")
            linhas.append("")
        Path(a.md).write_text("\n".join(linhas))
        print(f"gravado em {a.md}")
    print(json.dumps(tudo, indent=2, ensure_ascii=False))


def cmd_onde(a):
    c = cfg()
    r = decidir(c, a.tipo, a.lote)
    if a.json:
        print(json.dumps({k: v for k, v in r.items() if k not in ("mac", "pcs")}, ensure_ascii=False))
        return
    linha = ("PC " + r["pc_nome"]) if r["onde"] == "pc" else "MAC (com nice -n 10)"
    print(f"{linha}: {r['motivo']}")
    if a.lote:
        print("Lote: " + ", ".join(f"{v} no {k}" for k, v in r["lote"].items()) + " (rode as partes ao mesmo tempo)")


def cmd_roda(a):
    c = cfg()
    cmd = " ".join(a.comando[1:] if a.comando and a.comando[0] == "--" else a.comando)
    if not cmd:
        morrer("faltou o comando depois de --")
    if a.mac:
        m, _ = job_mac(cmd, a.nome, a.cwd)
        jid = m["id"]
    else:
        nome = a.pc or principal(c)
        if not nome:
            morrer("nenhum PC cadastrado")
        jid = roda_pc(c, nome, cmd, a.cwd, a.nome)
    print(jid)
    if a.espera:
        sys.exit(0 if esperar(c, jid) else 1)


def cmd_jobs(a):
    c = cfg()
    linhas = []
    for n in ordem_pcs(c):
        try:
            for m in chamar(c, n, "GET", f"/jobs?n={a.n}", timeout=5):
                linhas.append((m["inicio"], f"{n}:{m['id']} {m['estado']} {m['segundos']}s {slug(m['nome'])} {n} {m['cmd'][:150]}"))
        except Exception:
            pass
    if JOBS_MAC.exists():
        for f in sorted(JOBS_MAC.glob("mac-*.json"))[-a.n:]:
            m = info_mac(f.stem)
            linhas.append((m["inicio"], f"{m['id']} {m['estado']} {m['segundos']}s {slug(m['nome'])} mac {m['cmd'][:150]}"))
    for _, l in sorted(linhas, reverse=True)[: a.n]:
        print(l.replace("\n", " "))


def slug(s):
    return re.sub(r"\s+", "_", s.strip()) or "job"


def cmd_log(a):
    c = cfg()
    onde, i = separar(a.id)
    if onde == "mac":
        print(Path(info_mac(i)["log"]).read_text(errors="replace"))
    else:
        print(chamar(c, onde, "GET", f"/log?id={i}&desde=0")["texto"])


def cmd_espera(a):
    c = cfg()
    ok = all([esperar(c, j, mostrar=len(a.ids) == 1) for j in a.ids])
    sys.exit(0 if ok else 1)


def cmd_cancela(a):
    c = cfg()
    onde, i = separar(a.id)
    if onde == "mac":
        m = info_mac(i)
        try:
            os.killpg(m["pid"], 15)
        except OSError:
            pass
        print("cancelado")
    else:
        print(chamar(c, onde, "POST", "/cancela", {"id": i}))


def cmd_envia(a):
    c = cfg()
    nome = a.pc or principal(c)
    rel = (a.para.rstrip("/") + "/" if a.para else "") + Path(a.arquivo).name
    print(enviar_arquivo(c, nome, a.arquivo, rel))


def cmd_traz(a):
    c = cfg()
    baixar_arquivo(c, a.pc or principal(c), a.caminho, a.destino)
    print(a.destino)


def cmd_pausa(a):
    c = cfg()
    print(chamar(c, a.pc or principal(c), "POST", "/pausa", {"pausar": not a.volta}))


# ---------------- fila dinâmica ----------------
def fila(c, itens, trabalho_pc, trabalho_mac, usar_mac=True, usar_pcs=True):
    """Cada máquina livre pega um item por vez; o PC principal parte primeiro. Item que falha no PC volta à fila
    e é refeito por outra máquina (uma vez). Devolve {item: (maquina, ok)}."""
    q = queue.Queue()
    for it in itens:
        q.put((it, 0))
    res, trava = {}, threading.Lock()
    pcs = [n for n in ordem_pcs(c) if usar_pcs and pc_livre(c, estado_pc(c, n), True)]

    def worker(maq):
        while True:
            try:
                it, tent = q.get_nowait()
            except queue.Empty:
                return
            try:
                ok = trabalho_mac(it) if maq == "mac" else trabalho_pc(maq, it)
            except Exception as e:
                print(f"[{maq}] {it}: {e}", flush=True)
                ok = False
            if not ok and tent == 0:
                q.put((it, 1))
                continue
            with trava:
                res[it] = (maq, ok)

    ths = []
    for n in pcs:
        t = threading.Thread(target=worker, args=(n,))
        t.start()
        ths.append(t)
    if usar_mac or not pcs:
        time.sleep(0.5 if pcs else 0)  # o primeiro item é do PC
        t = threading.Thread(target=worker, args=("mac",))
        t.start()
        ths.append(t)
    for t in ths:
        t.join()
    return res


def cmd_reparte(a):
    c = cfg()
    itens = list(a.item or [])
    if a.de:
        itens += [l.strip() for l in Path(a.de).read_text().splitlines() if l.strip()]
    tmpl = " ".join(a.comando[1:] if a.comando and a.comando[0] == "--" else a.comando)
    if not tmpl and a.tipo and " " in a.tipo:  # sem tipo, o argparse põe o comando no lugar dele
        tmpl = a.tipo
    if not tmpl:
        morrer("faltou o comando depois de --")

    def no_pc(n, it):
        return esperar(c, roda_pc(c, n, tmpl.replace("{item}", it).replace("{pc}", n), a.cwd, f"{a.nome}-{it}"), False)

    def no_mac(it):
        m, p = job_mac(a.mac.replace("{item}", it), f"{a.nome}-{it}")
        p.wait()
        return info_mac(m["id"])["estado"] == "ok"

    res = fila(c, itens, no_pc, no_mac, usar_mac=bool(a.mac))
    for it, (maq, ok) in res.items():
        print(f"{'ok ' if ok else 'ERRO'} {it} ({maq})")
    sys.exit(0 if all(ok for _, ok in res.values()) else 1)


# ---------------- encoders ----------------
def encoder_args(maquina, codec, bitrate, dez_bits, fps):
    """Argumentos de vídeo do encoder de GPU de cada máquina. Mesmo bitrate e mesmo GOP nas duas."""
    g = str(max(1, round(fps * 2)))
    forcar = os.environ.get("PONTEKIT_ENCODER_" + ("MAC" if maquina == "mac" else "PC"))
    br = ["-b:v", bitrate, "-maxrate", mult(bitrate, 1.5), "-bufsize", mult(bitrate, 2)]
    if codec == "prores":
        enc = forcar or ("prores_videotoolbox" if maquina == "mac" else "prores_ks")
        return ["-c:v", enc, "-profile:v", "3", "-pix_fmt", "yuv422p10le"] if enc != "prores_videotoolbox" else \
            ["-c:v", enc, "-profile:v", "hq"]
    pix = ["-pix_fmt", "p010le" if dez_bits else ("nv12" if maquina == "mac" else "yuv420p")]
    if forcar:
        enc = forcar
        extra = ["-preset", "fast"] if forcar.startswith("lib") else []
    elif maquina == "mac":
        enc = f"{codec}_videotoolbox"
        extra = ["-profile:v", "main10"] if (dez_bits and codec == "hevc") else (["-profile:v", "high"] if codec == "h264" else [])
    else:
        enc = f"{codec}_nvenc"
        extra = ["-preset", "p5", "-rc", "vbr"] + (["-profile:v", "main10"] if (dez_bits and codec == "hevc") else [])
    return ["-c:v", enc, *extra, *br, "-g", g, *pix]


def mult(br, f):
    m = re.match(r"([\d.]+)([kKmM]?)", br)
    return f"{float(m.group(1)) * f:g}{m.group(2)}"


def probe(arq):
    j = json.loads(_rodar([FP, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(arq)], 60) or "{}")
    v = next((s for s in j.get("streams", []) if s["codec_type"] == "video"), None)
    au = next((s for s in j.get("streams", []) if s["codec_type"] == "audio"), None)
    if not v:
        morrer(f"sem vídeo em {arq}")
    num, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    return {"fps": fps, "dur": float(j["format"].get("duration") or 0), "w": v["width"], "h": v["height"],
            "audio": au["codec_name"] if au else None, "pix": v.get("pix_fmt", "")}


def contar_quadros(arq, decodificar=False):
    """Pacotes (rápido) ou quadros decodificados de fato (pega emenda com tempo errado, que os pacotes não mostram)."""
    modo, campo = ("-count_frames", "nb_read_frames") if decodificar else ("-count_packets", "nb_read_packets")
    out = _rodar([FP, "-v", "error", modo, "-select_streams", "v:0", "-show_entries",
                  f"stream={campo}", "-of", "csv=p=0", str(arq)], 1800)
    return int(out.strip() or 0)


# ---------------- render dividido ----------------
def cmd_divide(a):
    c = cfg()
    ent, saida = Path(a.entrada).resolve(), Path(a.saida).resolve()
    info_ = probe(ent)
    br = a.bitrate or ("80M" if info_["w"] * info_["h"] > 2100000 else "25M")
    trab = saida.parent / f".divide_{saida.stem}"
    if trab.exists():
        shutil.rmtree(trab)
    (trab / "seg").mkdir(parents=True)
    (trab / "out").mkdir()
    pcs = [n for n in ordem_pcs(c) if not a.so_mac and pc_livre(c, estado_pc(c, n), True)]
    maqs = len(pcs) + (0 if a.so_pc else 1)
    n = a.partes or max(2 * maqs, min(60, math.ceil(info_["dur"] / 30)))
    seg_t = max(2.0, info_["dur"] / n)
    t0 = time.time()
    print(f"Dividindo {ent.name} ({info_['dur']:.0f}s, {info_['w']}x{info_['h']} {info_['fps']:.3f} fps) em ~{n} pedaços; "
          f"máquinas: {', '.join(pcs + ([] if a.so_pc else ['mac']))}", flush=True)
    r = subprocess.run([FF, "-v", "error", "-y", "-i", str(ent), "-map", "0:v:0", "-c", "copy", "-f", "segment",
                        "-segment_time", f"{seg_t:.3f}", "-reset_timestamps", "1", "-segment_format", "matroska",
                        str(trab / "seg" / "s%04d.mkv")], capture_output=True, text=True)
    if r.returncode:
        morrer("falhou ao dividir: " + r.stderr[-800:])
    segs = sorted((trab / "seg").glob("s*.mkv"))
    ext = ".mov" if a.codec == "prores" else ".ts"
    fmt = ["-f", "mov"] if a.codec == "prores" else ["-f", "mpegts"]
    job = os.urandom(3).hex()
    print(f"{len(segs)} pedaços (cortados nos quadros-chave, sem perda).", flush=True)

    def args(maq):
        return encoder_args(maq, a.codec, br, a.dez_bits, info_["fps"])

    def no_mac(s):
        s = Path(s)
        out = trab / "out" / (s.stem + ext)
        cmd = ["nice", "-n", "10", FF, "-v", "error", "-y", "-hwaccel", "videotoolbox", "-i", str(s), "-an",
               *args("mac"), *fmt, str(out)]
        ok = subprocess.run(cmd, capture_output=True, text=True)
        if ok.returncode:
            print(f"[mac] {s.name}: {ok.stderr[-400:]}", flush=True)
        else:
            print(f"[mac] {s.name} ok", flush=True)
        return ok.returncode == 0

    def no_pc(nome, s):
        s = Path(s)
        rel = f"divide_{job}/{s.name}"
        remoto = enviar_arquivo(c, nome, s, rel)
        saida_rel = f"divide_{job}/{s.stem}{ext}"
        dec = [] if os.environ.get("PONTEKIT_ENCODER_PC") else ["-hwaccel", "cuda"]
        partes = ["ffmpeg", "-v", "error", "-y", *dec, "-i", f'"{remoto}"', "-an", *args(nome), *fmt,
                  f'"{remoto[: -len(s.name)]}{s.stem}{ext}"']
        jid = roda_pc(c, nome, " ".join(partes), None, f"divide-{s.stem}")
        if not esperar(c, jid, False):
            print(f"[{nome}] {s.name}: falhou ({jid}); vai para outra máquina", flush=True)
            return False
        baixar_arquivo(c, nome, saida_rel, trab / "out" / (s.stem + ext))
        print(f"[{nome}] {s.name} ok", flush=True)
        return True

    res = fila(c, [str(s) for s in segs], no_pc, no_mac, usar_mac=not a.so_pc, usar_pcs=not a.so_mac)
    for nome in pcs:
        try:
            chamar(c, nome, "POST", "/apaga", {"caminho": f"divide_{job}"})
        except Exception:
            pass
    falhas = [Path(s).name for s, (_, ok) in res.items() if not ok]
    if falhas:
        morrer(f"pedaços que falharam nas duas máquinas: {falhas}. Pasta de trabalho: {trab}")
    lista = trab / "lista.txt"
    lista.write_text("".join(f"file '{trab / 'out' / (s.stem + ext)}'\n" for s in segs))
    audio = []
    if info_["audio"]:
        audio = ["-map", "1:a:0", "-c:a", "copy" if info_["audio"] in ("aac", "alac", "pcm_s16le", "pcm_s24le") and
                 (a.codec == "prores" or info_["audio"] == "aac") else "aac", *([] if info_["audio"] == "aac" else ["-b:a", "320k"])]
    if a.codec == "hevc":
        # Mac (VideoToolbox) e PC (NVENC) gravam parâmetros (VPS/SPS/PPS) diferentes: por concat do ffmpeg o MP4 fica
        # com os da 1ª parte e o player da Apple trava na emenda. A junção vai pelo AVFoundation (passthrough), que
        # guarda a descrição de cada pedaço: medido 1800/1800 quadros no AVFoundation e no ffmpeg, sem regravar nada.
        partes = []
        for s in segs:
            mp4 = trab / "out" / (s.stem + ".mp4")
            r = subprocess.run([FF, "-v", "error", "-y", "-i", str(trab / "out" / (s.stem + ext)), "-c", "copy",
                                "-tag:v", "hvc1", "-movflags", "+negative_cts_offsets", str(mp4)],
                               capture_output=True, text=True)  # com B-frames, sem isto o tempo volta em cada emenda
            if r.returncode:
                morrer("falhou ao preparar " + s.stem + ": " + r.stderr[-400:])
            partes.append(str(mp4))
        junta = AQUI / "junta"
        cmd = [str(junta)] if junta.exists() else ["swift", str(AQUI / "junta.swift")]
        r = subprocess.run(cmd + [str(saida), str(ent), *partes], capture_output=True, text=True)
        if r.returncode or not saida.exists():
            morrer("falhou ao juntar (AVFoundation): " + (r.stderr or r.stdout)[-800:])
    else:
        r = subprocess.run([FF, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lista), "-i", str(ent),
                            "-map", "0:v:0", *audio, "-c:v", "copy", "-movflags", "+faststart", str(saida)],
                           capture_output=True, text=True)
        if r.returncode:
            morrer("falhou ao juntar: " + r.stderr[-800:])
    q_ent, q_sai = contar_quadros(ent), contar_quadros(saida, decodificar=True)
    dec = subprocess.run([FF, "-v", "error", "-hwaccel", "videotoolbox", "-i", str(saida), "-f", "null", "-"],
                         capture_output=True, text=True)
    erros = [l for l in dec.stderr.splitlines() if l.strip()]
    quem = {}
    for _, (maq, _) in res.items():
        quem[maq] = quem.get(maq, 0) + 1
    print(f"\nPronto em {time.time() - t0:.0f}s: {saida}")
    print(f"Pedaços por máquina: {quem}")
    print(f"Quadros: entrada {q_ent}, saída {q_sai} " + ("(iguais)" if q_ent == q_sai else "(DIFERENTE: conferir!)"))
    print("Decodificação do arquivo inteiro: " + ("limpa" if not erros else f"{len(erros)} avisos: {erros[:3]}"))
    if q_ent == q_sai and not erros and not a.manter:
        shutil.rmtree(trab)
    sys.exit(0 if q_ent == q_sai and not erros else 2)


# ---------------- teste curto de GPU ----------------
def cmd_teste_gpu(a):
    """10 s de vídeo, GPU x CPU em cada máquina: tempo e SSIM contra a origem. Curto de propósito."""
    c = cfg()
    pasta = ESTADO_DIR / "teste-gpu"
    if pasta.exists():
        shutil.rmtree(pasta)
    pasta.mkdir(parents=True)
    clip = pasta / "clip.mp4"
    if a.clip:
        subprocess.run([FF, "-v", "error", "-y", "-ss", "0", "-i", a.clip, "-t", "10", "-an", "-c:v", "libx264", "-crf", "12",
                        "-preset", "veryfast", str(clip)], check=True)
    else:
        subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30",
                        "-t", "10", "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", str(clip)], check=True)
    quadros = contar_quadros(clip)
    ver = c.get("veredito", {})

    def ssim(arq):
        out = subprocess.run([FF, "-v", "info", "-i", str(arq), "-i", str(clip), "-lavfi", "ssim", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        m = re.search(r"All:([\d.]+)", out)
        return float(m.group(1)) if m else None

    # Mac
    resultado = {}
    for rot, enc in (("gpu", ["-c:v", "h264_videotoolbox", "-b:v", "20M"]), ("cpu", ["-c:v", "libx264", "-preset", "medium", "-b:v", "20M"])):
        out = pasta / f"mac_{rot}.mp4"
        t = time.time()
        subprocess.run([FF, "-v", "error", "-y", *(["-hwaccel", "videotoolbox"] if rot == "gpu" else []), "-i", str(clip), *enc, str(out)])
        dt = time.time() - t
        resultado[rot] = {"fps": round(quadros / dt, 1), "ssim": ssim(out)}
    ver["mac"] = {"h264": "h264_videotoolbox", "hevc": "hevc_videotoolbox", "fps_gpu": resultado["gpu"]["fps"],
                  "fps_cpu": resultado["cpu"]["fps"], "ssim_gpu": resultado["gpu"]["ssim"], "ssim_cpu": resultado["cpu"]["ssim"]}
    print(f"Mac: GPU (VideoToolbox) {resultado['gpu']}  CPU (libx264) {resultado['cpu']}")
    for n in ordem_pcs(c):
        if not online(c, n):
            print(f"PC {n}: fora do ar, pulei")
            continue
        remoto = enviar_arquivo(c, n, clip, "teste-gpu/clip.mp4")
        base = remoto[: -len("clip.mp4")]
        res = {}
        for rot, enc in (("gpu", '-hwaccel cuda -i "{0}clip.mp4" -c:v h264_nvenc -preset p5 -b:v 20M "{0}pc_gpu.mp4"'),
                         ("cpu", '-i "{0}clip.mp4" -c:v libx264 -preset medium -b:v 20M "{0}pc_cpu.mp4"')):
            cmd = ("$t=[Diagnostics.Stopwatch]::StartNew(); ffmpeg -v error -y " + enc.format(base) +
                   "; if ($LASTEXITCODE) { exit 1 }; 'TEMPO=' + $t.Elapsed.TotalSeconds")
            if os.name != "nt" and c["pcs"][n]["host"] in ("127.0.0.1", "localhost"):  # teste local do kit
                cmd = f"s=$(date +%s.%N); ffmpeg -v error -y {enc.format(base).replace('-hwaccel cuda ', '').replace('h264_nvenc -preset p5', 'libx264 -preset ultrafast')} && echo TEMPO=$(echo \"$(date +%s.%N)-$s\" | bc)"
            jid = roda_pc(c, n, cmd, None, f"teste-gpu-{rot}")
            ok = esperar(c, jid, False)
            log = chamar(c, n, "GET", f"/log?id={separar(jid)[1]}&desde=0")["texto"]
            m = re.search(r"TEMPO=([\d.,]+)", log)
            if not ok or not m:
                res[rot] = {"erro": log[-300:]}
                continue
            local = pasta / f"{n}_{rot}.mp4"
            baixar_arquivo(c, n, f"teste-gpu/pc_{rot}.mp4", local)
            res[rot] = {"fps": round(quadros / float(m.group(1).replace(",", ".")), 1), "ssim": ssim(local)}
        print(f"PC {n}: GPU (NVENC) {res.get('gpu')}  CPU (libx264) {res.get('cpu')}")
        ver[n] = {"h264": "h264_nvenc", "hevc": "hevc_nvenc", "fps_gpu": res.get("gpu", {}).get("fps"),
                  "fps_cpu": res.get("cpu", {}).get("fps"), "ssim_gpu": res.get("gpu", {}).get("ssim"),
                  "ssim_cpu": res.get("cpu", {}).get("ssim")}
        try:
            chamar(c, n, "POST", "/apaga", {"caminho": "teste-gpu"})
        except Exception:
            pass
    c["veredito"] = ver
    salvar(c)
    print("\nVeredito gravado (pesa a divisão dos lotes). Regra: GPU vale quando o SSIM dela fica até 0,01 abaixo do da CPU "
          "(diferença invisível). Se ficar pior que isso, suba o bitrate da GPU antes de cogitar CPU.")
    print(json.dumps(ver, indent=2))


def cmd_lembrete(a):
    pass  # compatibilidade com a documentação da produtora: nenhum modo especial neste kit


def main():
    ap = argparse.ArgumentParser(prog="pc", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest="cmd", required=True)
    p = s.add_parser("conectar"); p.add_argument("host"); p.add_argument("token"); p.add_argument("--nome", default="pc"); p.add_argument("--porta", type=int, default=17851); p.set_defaults(f=cmd_conectar)
    p = s.add_parser("estado"); p.add_argument("--json", action="store_true"); p.add_argument("--leve", action="store_true"); p.set_defaults(f=cmd_estado)
    p = s.add_parser("hardware"); p.add_argument("--md"); p.set_defaults(f=cmd_hardware)
    p = s.add_parser("teste-gpu"); p.add_argument("--clip"); p.set_defaults(f=cmd_teste_gpu)
    p = s.add_parser("onde"); p.add_argument("tipo"); p.add_argument("--lote", type=int); p.add_argument("--json", action="store_true")
    p.add_argument("--entrada", action="append"); p.add_argument("--min"); p.add_argument("--pc"); p.set_defaults(f=cmd_onde)
    p = s.add_parser("roda"); p.add_argument("--pc"); p.add_argument("--mac", action="store_true"); p.add_argument("--nome", default="job")
    p.add_argument("--cwd"); p.add_argument("--espera", action="store_true"); p.add_argument("--gpu", action="store_true")
    p.add_argument("comando", nargs=argparse.REMAINDER); p.set_defaults(f=cmd_roda)
    p = s.add_parser("reparte"); p.add_argument("tipo", nargs="?", default="render"); p.add_argument("--item", action="append"); p.add_argument("--de")
    p.add_argument("--mac"); p.add_argument("--cwd"); p.add_argument("--nome", default="lote"); p.add_argument("--espera", action="store_true")
    p.add_argument("--gpu", action="store_true"); p.add_argument("comando", nargs=argparse.REMAINDER); p.set_defaults(f=cmd_reparte)
    p = s.add_parser("divide"); p.add_argument("entrada"); p.add_argument("saida"); p.add_argument("--codec", default="h264", choices=["h264", "hevc", "prores"])
    p.add_argument("--bitrate"); p.add_argument("--10bit", dest="dez_bits", action="store_true"); p.add_argument("--partes", type=int)
    p.add_argument("--so-pc", action="store_true"); p.add_argument("--so-mac", action="store_true"); p.add_argument("--manter", action="store_true"); p.set_defaults(f=cmd_divide)
    p = s.add_parser("jobs"); p.add_argument("-n", type=int, default=40); p.set_defaults(f=cmd_jobs)
    p = s.add_parser("log"); p.add_argument("id"); p.set_defaults(f=cmd_log)
    p = s.add_parser("espera"); p.add_argument("ids", nargs="+"); p.set_defaults(f=cmd_espera)
    p = s.add_parser("cancela"); p.add_argument("id"); p.set_defaults(f=cmd_cancela)
    p = s.add_parser("envia"); p.add_argument("arquivo"); p.add_argument("--para"); p.add_argument("--pc"); p.set_defaults(f=cmd_envia)
    p = s.add_parser("traz"); p.add_argument("caminho"); p.add_argument("destino"); p.add_argument("--pc"); p.set_defaults(f=cmd_traz)
    p = s.add_parser("pausa"); p.add_argument("--volta", action="store_true"); p.add_argument("--pc"); p.set_defaults(f=cmd_pausa)
    p = s.add_parser("lembrete"); p.add_argument("resto", nargs="*"); p.set_defaults(f=cmd_lembrete)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
