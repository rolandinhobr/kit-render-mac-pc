# Kit de render Mac + PC

Faz o MacBook (chip Apple M) e o PC (placa NVIDIA) renderizarem juntos, **sempre na GPU**, com o PC primeiro na fila,
e corrige a faixa de processamento do Claude Code (mod `processamento`) para mostrar o PC.

## Como usar

1. No Mac, clone e abra o Claude Code na pasta:
   ```
   git clone https://github.com/rolandinhobr/kit-render-mac-pc.git && cd kit-render-mac-pc && claude
   ```
2. Diga: **"faz o onboarding"**. O Claude segue o `ONBOARDING.md`: instala, analisa o hardware das duas máquinas,
   faz um teste curto de GPU, troca a documentação de render da sua produtora e corrige o mod.
3. Quando ele pedir, rode no PC (PowerShell como Administrador) o instalador do agente e cole aqui a linha que ele
   imprimir (`pc conectar ...`).

## O que tem aqui

| Pasta | O que é |
|---|---|
| `ponte/pc.py` | o comando `pc` do Mac: estado, decisão (PC primeiro), fila nas duas máquinas, render dividido, teste de GPU |
| `ponte/agente.py` | o agente que roda no PC e recebe as tarefas pela rede local (porta 17851, com token) |
| `ponte/instalar_mac.sh`, `ponte/instalar_pc.ps1` | instaladores |
| `ponte/junta.swift` | junção de HEVC pela AVFoundation (pedaços de NVENC e VideoToolbox no mesmo arquivo) |
| `mod/processamento/` | o mod da faixa, corrigido (sem caminho de usuário fixo; PC principal com qualquer nome) |
| `docs/RENDER.md` | modelo da nova documentação de render da produtora |
| `skill/ponte-pc/` | a skill que as sessões carregam antes de renderizar |

## Render dividido

`pc divide entrada.mov saida.mp4 --codec hevc` corta a origem nos quadros-chave (sem perda), manda os pedaços numa
fila dinâmica para o PC (NVENC) e o Mac (VideoToolbox) ao mesmo tempo, refaz na outra máquina o que falhar, junta sem
recodificar, põe o áudio da origem e confere quadros e decodificação. Testado: 1800/1800 quadros em H.264, HEVC e
ProRes, inclusive com pedaços de encoders diferentes no mesmo arquivo, abrindo no ffmpeg e na AVFoundation (QuickTime).
