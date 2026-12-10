#!/usr/bin/python3
"""Uma rodada da faixa do processamento para o Mac inteiro: pc estado --leve, pc jobs e, com tarefa na nuvem
rodando, pc nuvem lista. Só uma rodada por vez entre todas as sessões abertas: a trava é um flock em rodada.lock,
que o kernel solta se o dono morrer. Quem não pega a trava sai na hora e a sessão fica com o cache que já existe,
mesmo velho (29/10/2026: 28 sessões rodando pc estado juntas levaram a carga do Mac a 300).

Uso: rodada.py <segundos em que o cache ainda vale>
Saída: o cache em JSON (código 0); 75 se outra sessão está na rodada; 77 se a pasta do cache está sem escrita
(faixa congelada à mão).
"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time

PASTA = os.environ.get("PROCESSAMENTO_PASTA") or os.path.expanduser("~/.cache/processamento")
PC = os.environ.get("PROCESSAMENTO_PC") or os.path.expanduser("~/.local/bin/pc")
CACHE = os.path.join(PASTA, "ultimo.json")
TRAVA = os.path.join(PASTA, "rodada.lock")
# As sessões abertas antes desta versão olham só "at" e chamam a Ponte quando ele passa de 4,5 s: com ele 30 dias
# à frente, elas leem o que esta rodada grava e não rodam nada.
LEGADO_MS = 30 * 24 * 3600 * 1000
ATIVO = ("rodando", "fila", "na_fila")

# processos pesados do Mac fora da Ponte (ffmpeg, script direto numa sessão etc.): sem isto, carga real (CPU alta)
# não aparecia em nenhum job da faixa (04/12/2026).
PROC_CPU_MINIMO = 15.0  # %CPU abaixo disso não é "processamento pesado"
PROC_MAX = 5  # não floodar a faixa: só os mais pesados
# apps do sistema, daemons do macOS e os próprios apps do dia a dia (Claude, a CLI dele, Ponte Desk, ChatGPT/Codex):
# nenhum deles é "processamento pesado" no sentido da faixa, mesmo quando picam de CPU.
PROC_RUIDO_PREFIXOS = ("/System/", "/Applications/", "/usr/libexec/", "/usr/sbin/")
PROC_RUIDO_CONTEM = ("/Library/Application Support/Claude/",)
# "top": a própria medição de CPU do pc.py (estado_mac()), não processamento; pega mesmo rodando em outra sessão.
PROC_RUIDO_NOME = ("top",)


def _segundos_de_etime(etime):
    """'MM:SS', 'HH:MM:SS' ou 'D-HH:MM:SS' (formato do ps do macOS) -> segundos."""
    dias = 0
    if "-" in etime:
        dias_s, etime = etime.split("-", 1)
        dias = int(dias_s)
    partes = [int(p) for p in etime.split(":")]
    while len(partes) < 3:
        partes.insert(0, 0)
    h, m, s = partes
    return dias * 86400 + h * 3600 + m * 60 + s


INTERPRETES = ("python", "node", "pwsh", "powershell", "powershell.exe", "sh", "bash", "zsh")


def _nome_mais_util(nome, cmd):
    """'Python' ou 'node' sozinho não diz nada: troca pelo nome do script, quando dá para achar um token com essa
    cara no comando (ex.: 'Python 07.../som_cena07.py' -> 'som_cena07.py')."""
    if nome.lower().startswith(INTERPRETES):
        for tok in cmd.split():
            if re.search(r"\.(py|js|mjs|ts|sh|ps1)$", tok):
                return os.path.basename(tok)
    return nome


def processos_mac_pesados():
    """Linhas no formato de 'pc jobs' para processos do dono rodando pesado fora da Ponte (ffmpeg, script direto no
    Bash de uma sessão, DaVinci etc.): a faixa já lê 'mac-...' como job do Mac (register.tsx), então isto basta para
    aparecerem junto com os jobs de verdade, sem precisar passar pelo pc roda."""
    try:
        p = subprocess.run(["/bin/ps", "-axo", "pid=,etime=,pcpu=,command="],
                           capture_output=True, text=True, timeout=5)
    except Exception:
        return []
    candidatos = []
    meu_pid = os.getpid()
    for linha in (p.stdout or "").splitlines():
        m = re.match(r"\s*(\d+)\s+(\S+)\s+([\d.]+)\s+(.*)$", linha)
        if not m:
            continue
        pid, etime, cpu, cmd = m.groups()
        pid, cpu = int(pid), float(cpu)
        nome = _nome_mais_util(os.path.basename(cmd.split(" ", 1)[0]) or "proc", cmd)
        if (pid == meu_pid or cpu < PROC_CPU_MINIMO or cmd.startswith(PROC_RUIDO_PREFIXOS)
                or nome in PROC_RUIDO_NOME or any(r in cmd for r in PROC_RUIDO_CONTEM)):
            continue
        candidatos.append((cpu, pid, etime, nome, cmd))
    linhas = []
    for cpu, pid, etime, nome, cmd in sorted(candidatos, reverse=True)[:PROC_MAX]:
        try:
            segundos = _segundos_de_etime(etime)
        except ValueError:
            segundos = 0
        linhas.append("mac-proc-%d rodando %ds %s local %s" %
                       (pid, segundos, nome, cmd.replace("\n", " ")[:160]))
    return linhas


def agora():
    return int(time.time() * 1000)


def ler_cache():
    try:
        with open(CACHE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def rodar(*argv):
    p = subprocess.Popen([PC, *argv], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return p


def saida(p, timeout=25):
    try:
        return p.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return ""


def main():
    fresco_ms = float(sys.argv[1]) * 1000 if len(sys.argv) > 1 else 30000
    if not os.access(PASTA, os.W_OK) and os.path.isdir(PASTA):
        sys.exit(77)
    os.makedirs(PASTA, exist_ok=True)
    trava = open(TRAVA, "a+")
    try:
        fcntl.flock(trava, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(75)
    velho = ler_cache()
    if velho and agora() - velho.get("medido", 0) < fresco_ms:  # outra sessão acabou de rodar
        print(json.dumps(velho))
        return
    inicio = agora()
    trava.truncate(0)
    trava.write(json.dumps({"pid": os.getpid(), "inicio": inicio}))
    trava.flush()

    estado, jobs = rodar("estado", "--json", "--leve"), rodar("jobs", "-n", "40")
    estado, jobs = saida(estado), saida(jobs)
    extra = processos_mac_pesados()
    if extra:
        jobs = jobs.rstrip("\n") + "\n" + "\n".join(extra) + "\n"
    nuvem = ""
    if any(len(p) > 1 and p[0].startswith("nuvem-") and p[1] in ATIVO for p in map(str.split, jobs.splitlines())):
        nuvem = saida(rodar("nuvem", "lista"))

    fim = agora()
    novo = {"medido": inicio, "at": inicio + LEGADO_MS, "duracao_ms": fim - inicio,
            "estado": estado, "jobs": jobs, "nuvem": nuvem}
    tmp = CACHE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(novo, f)
    os.replace(tmp, CACHE)  # troca de uma vez: ninguém lê o arquivo pela metade
    trava.truncate(0)
    trava.flush()
    print(json.dumps(novo))


if __name__ == "__main__":
    main()
