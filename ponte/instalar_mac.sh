#!/bin/bash
# Instala a Ponte do kit no Mac: o comando `pc`, a junção nativa de HEVC e a correção do mod `processamento`.
# Uso: bash ponte/instalar_mac.sh   (de dentro do repositório)
set -e
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/.local/share/ponte-kit"
BIN="$HOME/.local/bin"
DATA="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$DEST" "$BIN"

command -v ffmpeg >/dev/null || { echo "Instalando ffmpeg (Homebrew)..."; brew install ffmpeg; }
ffmpeg -hide_banner -encoders 2>/dev/null | grep -q h264_videotoolbox && echo "ffmpeg com VideoToolbox: ok" || echo "AVISO: ffmpeg sem VideoToolbox"

cp "$REPO/ponte/pc.py" "$REPO/ponte/agente.py" "$REPO/ponte/junta.swift" "$DEST/"
chmod +x "$DEST/pc.py"
if swiftc -O "$DEST/junta.swift" -o "$DEST/junta" 2>/dev/null; then echo "junção HEVC (AVFoundation): compilada"
else echo "AVISO: swiftc indisponível (xcode-select --install); a junção HEVC usa 'swift junta.swift', mais lenta."; fi

# `pc` antigo (cópia da Ponte de outra pessoa, caminhos que não existem aqui): guarda e troca
if [ -e "$BIN/pc" ] && [ "$(readlink "$BIN/pc")" != "$DEST/pc.py" ]; then
  mv "$BIN/pc" "$BIN/pc.antes-kit-$DATA"; echo "pc antigo guardado em $BIN/pc.antes-kit-$DATA"
fi
ln -sf "$DEST/pc.py" "$BIN/pc"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "export PATH=\"$BIN:\$PATH\"" >> "$HOME/.zshrc"; echo "PATH: ~/.local/bin adicionado ao ~/.zshrc";; esac

# mod processamento: acha onde está instalado e troca os arquivos corrigidos (guarda o antigo)
achou=0
while IFS= read -r pj; do
  MOD="$(dirname "$(dirname "$pj")")"
  grep -q '"processamento"' "$pj" || continue
  achou=1
  BK="$DEST/mod-antes-$DATA"; mkdir -p "$BK"; cp -R "$MOD/hooks" "$MOD/bin" "$MOD/types" "$BK/" 2>/dev/null || true
  cp "$REPO/mod/processamento/hooks/register.tsx" "$REPO/mod/processamento/hooks/band-client.tsx" "$REPO/mod/processamento/hooks/hooks.json" "$MOD/hooks/"
  mkdir -p "$MOD/bin" "$MOD/types"
  cp "$REPO/mod/processamento/bin/rodada.py" "$MOD/bin/"; chmod +x "$MOD/bin/rodada.py"
  cp "$REPO/mod/processamento/types/index.d.ts" "$MOD/types/"
  echo "mod corrigido em $MOD (antigo guardado em $BK)"
done < <(find "$HOME/.claude" -path '*/.claude-plugin/plugin.json' 2>/dev/null)
if [ $achou = 0 ]; then
  mkdir -p "$HOME/.claude/mods"; cp -R "$REPO/mod/processamento" "$HOME/.claude/mods/"
  echo "mod não estava instalado: copiado para ~/.claude/mods/processamento"
fi
echo
echo "Pronto. Falta cadastrar o PC: pc conectar <ip> <token>  (o instalador do PC imprime a linha)"
