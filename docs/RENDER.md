# Render: Mac + PC, GPU sempre

<!-- MODELO. O onboarding copia este arquivo para Ferramentas/render/RENDER.md da produtora e troca os campos
{{...}} pelo que mediu. Este documento SUBSTITUI toda a doutrina de render anterior da produtora (Ponte com
MONOBLOCO/RTX 5080/3090, M3 Max, NAS de outra casa, `pc davinci`, `pc espelho`, motor dividido de outra máquina). -->

Vale para toda sessão e toda área da produtora: render, encode, conversão, exportação, transcodificação em lote.
Quem executa é o comando `pc` (Ponte do kit, `~/.local/bin/pc`). Ele mede as máquinas, decide e divide.

## Máquinas (medido em {{DATA}} pelo `pc hardware`; detalhe em `HARDWARE.md`)

| Máquina | Hardware | Encoder de GPU | Velocidade medida (10 s 1080p) |
|---|---|---|---|
| **PC** (principal da fila) | {{PC_CPU}}, {{PC_RAM}} GB, {{PC_GPU}} | NVENC (`h264_nvenc`, `hevc_nvenc`) | GPU {{PC_FPS_GPU}} fps · CPU {{PC_FPS_CPU}} fps |
| **Mac** (notebook) | {{MAC_CHIP}}, {{MAC_RAM}} GB | VideoToolbox (`h264_videotoolbox`, `hevc_videotoolbox`, `prores_videotoolbox`) | GPU {{MAC_FPS_GPU}} fps · CPU {{MAC_FPS_CPU}} fps |

Qualidade GPU x CPU no teste curto (SSIM contra a origem): PC {{PC_SSIM_GPU}} x {{PC_SSIM_CPU}}, Mac {{MAC_SSIM_GPU}} x
{{MAC_SSIM_CPU}}. Diferença de até 0,01 é invisível: **a GPU vale**.

## Inegociáveis

- **GPU sempre.** Nada de `libx264`/`libx265` quando há encoder de GPU. Se a qualidade da GPU parecer pior, sobe o
  bitrate da GPU; CPU só se a diferença continuar visível, e então se avisa o dono.
- **O PC é o primeiro da fila.** Toda tarefa pesada vai primeiro para o PC. O Mac é o notebook de trabalho: entra junto
  sempre que dá, mas nunca acima do teto (70% com o dono usando, 85% com ele longe), e sempre com `nice -n 10`.
- **As duas máquinas ao mesmo tempo, sempre que a tarefa permitir.** Nunca uma parada com trabalho na fila da outra.
  - Vídeo único longo (mais de ~2 min): `pc divide` (pedaços entre PC e Mac, fila dinâmica, junta sem recodificar).
  - Lote de arquivos: `pc reparte` (um item por vez em cada máquina livre; o PC começa).
  - Vídeo curto (menos de ~1 min): uma máquina só, a que o `pc onde` disser (dividir custa mais que ganha).
- **Conferir antes de entregar:** o `pc divide` já conta quadros (entrada = saída) e decodifica o arquivo inteiro. Se
  ele disser "DIFERENTE" ou avisos de decodificação, não entrega: refaz o pedaço ou numa máquina só.
- **Teste de GPU é curto.** O `pc teste-gpu` (10 s, GPU x CPU, SSIM) basta. Não se faz comparação quadro a quadro nem
  investigação de grão: parecido a olho = aprovado.

## Comandos

```
pc estado                                   # carga de cada máquina (também na faixa do mod processamento)
pc onde render [--lote N]                   # onde rodar agora; com --lote, quantos itens para cada máquina
pc divide entrada.mov saida.mp4 [--codec h264|hevc|prores] [--bitrate 40M] [--10bit]
pc reparte --item a.mov --item b.mov --mac 'ffmpeg -hwaccel videotoolbox -i "{item}" ... ' -- 'ffmpeg -hwaccel cuda -i "{item}" ...'
pc roda [--pc pc | --mac] [--espera] -- <comando>      # no PC o comando é PowerShell
pc envia arquivo [--para pasta] · pc traz <caminho no PC> destino · pc jobs · pc log ID · pc cancela ID
pc teste-gpu [--clip trecho.mov]            # refaz o teste curto (depois de trocar driver, máquina ou ffmpeg)
```

### Como o `pc divide` trabalha

1. Corta a origem nos quadros-chave, sem recodificar (nenhuma perda, nenhum quadro a mais ou a menos).
2. Fila dinâmica: o PC pega o 1º pedaço, o Mac o 2º; quem termina pega o próximo. Pedaço que falha numa máquina é
   refeito na outra.
3. Mesmo bitrate e mesmo GOP nas duas máquinas. O áudio sai uma vez só, da origem (sem emenda de áudio).
4. Junta: H.264 e ProRes pelo concat do ffmpeg; **HEVC pela junção nativa da Apple (AVFoundation, passthrough)**,
   porque NVENC e VideoToolbox gravam parâmetros diferentes e o concat do ffmpeg faz o QuickTime travar na emenda.
5. Confere quadros e decodificação e apaga a pasta de trabalho.

Bitrate padrão: 25 Mb/s até 1080p, 80 Mb/s em 4K. Entrega para YouTube: H.264 ou HEVC; master/intermediário: ProRes.

### Receitas de GPU (para `pc roda`/`pc reparte`)

- **PC (NVENC):** `ffmpeg -hwaccel cuda -i IN -c:v hevc_nvenc -preset p5 -rc vbr -b:v 40M -maxrate 60M -bufsize 80M -c:a copy OUT`
  (`h264_nvenc` igual; 10 bits: `-pix_fmt p010le -profile:v main10`).
- **Mac (VideoToolbox):** `nice -n 10 ffmpeg -hwaccel videotoolbox -i IN -c:v hevc_videotoolbox -b:v 40M -tag:v hvc1 -c:a copy OUT`
  (`h264_videotoolbox`; ProRes: `-c:v prores_videotoolbox -profile:v hq`).
- Caminhos no PC: o arquivo precisa estar lá. Use `pc envia` (vai para a área do agente) ou um disco de rede que as
  duas máquinas leiam; o `pc divide` cuida disso sozinho.

## Programas de edição (DaVinci, Premiere, Final Cut)

- **DaVinci Resolve:** Preferences > Memory and GPU > GPU processing mode Metal (Mac) / CUDA (PC), GPU marcada. No
  Deliver, H.264/H.265 com **Encoder: NVIDIA** (PC) ou **Apple** (Mac); "Use hardware acceleration if available"
  ligado. O Resolve gratuito não codifica H.264/H.265 por GPU no Windows: nesse caso exporte ProRes/DNxHR e codifique a
  entrega com `pc divide`.
- **Premiere / Media Encoder:** Encoding "Hardware Encoding"; Renderer "Mercury Playback Engine GPU (CUDA/Metal)".
- **Final Cut:** compartilhe em H.264/HEVC "Mais rápido" (hardware) ou ProRes e codifique com `pc divide`.
- Projeto longo e urgente: exporte o master (ProRes) da linha do tempo e faça a entrega com `pc divide`, que usa as
  duas GPUs juntas.

## Faixa de processamento (mod `processamento`)

Mostra Mac e PC (CPU, GPU, VRAM) e as tarefas rodando em cada um. Lê `pc estado --json` e `pc jobs`. Se o PC aparecer
"fora do ar": agente desligado (no PC, tarefa agendada "PonteKit Agente"), IP mudou (`pc conectar <ip novo> <token>`)
ou firewall. `/processamento` liga e desliga a faixa.
