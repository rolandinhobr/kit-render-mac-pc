---
name: ponte-pc
description: Decide onde rodar trabalho pesado (PC com placa NVIDIA, primeiro da fila, e o Mac notebook junto) e divide render entre as duas máquinas, sempre na GPU. Use ANTES de qualquer render, encode, exportação, conversão em lote, transcodificação, upscale ou geração por IA, e sempre que o usuário falar em PC, Windows, placa de vídeo, GPU, Ponte, render lento ou em usar os dois computadores.
---

# Ponte Mac + PC (kit de render)

A doutrina completa está em `Ferramentas/render/RENDER.md` da produtora (máquinas medidas, receitas, programas de
edição). Leia antes do primeiro render da sessão. Resumo do que não muda:

1. **GPU sempre**: NVENC no PC, VideoToolbox no Mac. CPU (`libx264`/`libx265`) só se a GPU ficar visivelmente pior
   depois de subir o bitrate.
2. **PC primeiro**, e **as duas máquinas juntas sempre que der**: o Mac entra com `nice -n 10` e só até o teto
   (70% com o dono usando, 85% longe). Quem aplica isso é o `pc`: não decida de cabeça.
3. Antes de cada etapa pesada: `pc onde <tipo> [--lote N]` e siga a resposta. Tarefa que cresceu (teste virou lote,
   segundos viraram minutos) pergunta de novo.
4. Vídeo longo: `pc divide entrada saida [--codec h264|hevc|prores]`. Lote: `pc reparte`. Curto: uma máquina.
5. Confira a saída (o `pc divide` já confere quadros e decodificação) antes de dizer que está pronto.
6. Teste de GPU x CPU é o curto (`pc teste-gpu`): parecido a olho basta. Nada de comparação quadro a quadro.

Comandos: `pc estado`, `pc onde`, `pc divide`, `pc reparte`, `pc roda [--pc|--mac] [--espera] -- cmd` (no PC é
PowerShell), `pc envia`, `pc traz`, `pc jobs`, `pc log`, `pc espera`, `pc cancela`, `pc hardware`, `pc teste-gpu`.

Comandos de outra Ponte (`pc davinci`, `pc espelho`, `pc claude`, `pc codex`, `pc nuvem`, `pc docs`, `pc offline`)
**não existem aqui**: se um documento antigo citar, ignore e use os acima.
