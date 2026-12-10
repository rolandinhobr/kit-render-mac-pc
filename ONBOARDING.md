# Onboarding (instruções para o Claude Code)

Você é o Claude Code do dono deste repositório. Ele tem uma produtora (estrutura clonada de outra produtora) com um
**MacBook (chip Apple M)** e um **PC com placa NVIDIA**, e os renders não estão usando a GPU de nenhum dos dois. A
faixa de processamento (mod `processamento`) também não mostra o PC. Este kit resolve as duas coisas.

**O prazo é curto: há um vídeo para renderizar logo depois disto.** Faça tudo sozinho, sem pedir confirmação a cada
passo, sem teste longo e sem investigação quadro a quadro. Pergunte ao dono só o que só ele sabe ou faz (rodar algo no
PC, onde está a produtora se você não achar, qual é o vídeo urgente). Fale com ele em português do Brasil.

Antes de começar, diga em 3 linhas o que vai fazer. Siga a ordem:

## 1. Diagnóstico rápido (2 min)

- `which pc; pc --help 2>&1 | head -3` e `ls ~/.config/ponte ~/.config/ponte-kit 2>/dev/null`: existe uma Ponte
  antiga? Se o `pc` antigo for a cópia de outra pessoa (caminhos `/Users/<outro usuário>`, PCs "monobloco" ou
  "presentebranco" que não existem aqui), ela é a causa de a GPU não ser usada: o instalador troca (guarda a antiga).
- Ache a produtora: a pasta com `CLAUDE.md` que fala em "Produtora" (procure em `~/Arquivos`, `~/Documents`,
  `~/Desktop`, `~`; não varra pastas do Google Drive). Se não achar em 1 minuto, pergunte.
- Ache o mod: `find ~/.claude -path '*/.claude-plugin/plugin.json' | xargs grep -l processamento`.

## 2. Mac

```
bash ponte/instalar_mac.sh
```
Instala o `pc` em `~/.local/bin`, compila a junção de HEVC e corrige o mod (os caminhos dele estavam fixos no usuário
de outra pessoa e o PC principal tinha nome fixo; por isso a faixa não mostrava a máquina dele). Se faltar Homebrew
ou as ferramentas de linha de comando da Apple (`xcode-select --install`), peça ao dono para instalar.

## 3. PC (precisa de alguém no PC)

O dono roda no PC, num **PowerShell como Administrador**, uma das duas:
- se o repositório estiver clonado no PC: `cd <repo>\ponte; Set-ExecutionPolicy -Scope Process Bypass -Force; .\instalar_pc.ps1`
- sem clonar: `Set-ExecutionPolicy -Scope Process Bypass -Force; irm https://raw.githubusercontent.com/rolandinhobr/kit-render-mac-pc/main/ponte/instalar_pc.ps1 | iex`

(Se ele tiver o Claude Code também no PC, pode pedir a ele que rode isso.) O script instala Python e FFmpeg com NVENC
se faltarem, liga o agente no logon, libera a porta 17851 no firewall e imprime a linha `pc conectar <ip> <token>`.
Peça ao dono que cole essa linha aqui e rode-a. Se `pc conectar` disser que não respondeu: mesma rede? firewall
(rede marcada como Pública)? IP de outra placa de rede? Resolva com ele.

Dica: peça ao dono que fixe o IP do PC no roteador (reserva de DHCP). Se o IP mudar, é só `pc conectar` de novo.

## 4. Análise de hardware e teste curto (5 min)

```
pc hardware --md /tmp/hardware.md
pc estado
pc teste-gpu            # 10 s, GPU x CPU nas duas máquinas; grava o veredito que pesa a divisão
```
Leia o resultado. Se o PC não tiver NVENC no FFmpeg, ou `nvidia-smi` faltar, resolva antes (driver NVIDIA atualizado;
o instalador põe o FFmpeg completo do Gyan). Se o dono tiver um trecho real de vídeo, `pc teste-gpu --clip <arquivo>`
é melhor que o padrão sintético. Não faça mais testes que esse.

## 5. Trocar a documentação de render da produtora

A produtora dele veio de outra casa, com outra máquina, outro PC e outra Ponte. Toda sessão dele lê essas regras e
tenta usar máquinas e comandos que não existem. Substitua:

1. Crie `Ferramentas/render/` na produtora, com:
   - `RENDER.md`: copie `docs/RENDER.md` deste kit e preencha os `{{...}}` com o que mediu (apague o comentário de modelo).
   - `HARDWARE.md`: o `/tmp/hardware.md` do passo 4.
2. Procure as regras antigas e troque por um apontamento ao `RENDER.md`:
   `grep -rlE "MONOBLOCO|monobloco|RTX 5080|5080|3090|PRESENTEBRANCO|M3 Max|NAS ROLANDINHO|pc davinci|pc espelho|pc reparte|ponte-pc|/gpu|GPU.md|Margem" <produtora> --include='*.md'`
   (fora `Projetos/` de cliente, que não fala de render). Em especial:
   - `CLAUDE.md` da produtora: a seção que fala de Ponte/GPU/render vira uma seção **Render** curta: "Todo render,
     encode e exportação segue `Ferramentas/render/RENDER.md`: GPU sempre, PC primeiro, as duas máquinas juntas
     (`pc divide`/`pc reparte`). Antes de render pesado, `pc onde`." E tire as linhas de ferramentas que não existem
     aqui (Ponte de outra casa, Margem, `/gpu` antigo, motor dividido entre PCs).
   - `Ferramentas/gpu/GPU.md` (se existir): troque o conteúdo por um parágrafo que manda ao `RENDER.md`.
   - `Ferramentas/CLAUDE.md` (índice): uma linha para `Ferramentas/render/`.
   - Skill `gpu` da produtora (`.claude/skills/gpu/SKILL.md`, se existir): resuma igual à skill deste kit.
3. Instale a skill: `mkdir -p ~/.claude/skills/ponte-pc && cp skill/ponte-pc/SKILL.md ~/.claude/skills/ponte-pc/`
   (guarde a antiga, se houver, como `SKILL.md.antes-kit`).
4. No `~/.claude/CLAUDE.md` do dono (instruções globais): se houver uma seção da Ponte de outra casa, troque pelo mesmo
   resumo de 3 linhas da seção Render. Se não houver, acrescente.
5. Se a produtora for um repositório Git, faça um commit com a troca.

Não apague nada: o que sair de um documento vai para `Ferramentas/render/_antes/` com o nome original.

## 6. Conferir a faixa

Peça ao dono para abrir uma sessão nova do Claude Code (o mod carrega no início da sessão) e olhar a faixa acima da
caixa de texto: tem que aparecer **Mac** e **PC**, com CPU/GPU/VRAM. Para provar as tarefas na faixa, rode um job no PC
enquanto ele olha: `pc roda --nome teste-faixa -- 'Start-Sleep 30'`. Se a faixa não aparecer: `/processamento` liga.

## 7. O vídeo urgente

Pergunte qual é o vídeo (ou projeto) e o formato de entrega, e renderize já pelo método novo:
- Arquivo para codificar/entregar: `pc divide <entrada> <saida.mp4> --codec h264` (ou `hevc`; 4K e 10 bits: `--10bit`).
- Projeto de DaVinci/Premiere: configure a GPU como no `RENDER.md` e exporte; se for longo, exporte o master em ProRes e
  faça a entrega com `pc divide`.
Mostre ao dono o tempo, quantos pedaços cada máquina fez e a conferência de quadros.

## 8. Fechamento

Conte ao dono, curto: o que estava errado, o que mudou, a velocidade medida de cada máquina, e como ver a faixa.
