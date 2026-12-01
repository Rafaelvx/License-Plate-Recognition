#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Localizador de Placas  (v3)
===========================
Procura as placas SOLICITADAS em fotos de uma pasta (inclusive a pasta do
Google Drive para computador) ou direto no Drive aberto no navegador.

Modo tela: com a primeira foto aberta no visualizador do Drive, o programa
passa as fotos sozinho (seta para a direita ou clique na seta marcada), espera
cada foto ficar nitida, le a data e a placa NA TELA e so BAIXA o arquivo original
das fotos que batem com as placas pedidas (clicando no botao Baixar que voce
marcou, ou com Shift+D no Google Fotos). A leitura roda em paralelo com a troca
de fotos; quando uma foto bate, o programa volta a ela, baixa e segue. Se logo
depois de uma foto identificada (ate N fotos seguintes, no mesmo dia) vier
outra do mesmo carro, do painel ou da carroceria, ela tambem e baixada e entra
no mesmo grupo, mesmo sem placa visivel; na duvida, lista (e voce exclui o que
nao for). Para ao passar da data limite ou apos N fotos iguais seguidas.

A ultima configuracao (inclusive as areas marcadas na tela) fica em
%APPDATA%\\LocalizadorPlacas\\configuracao.json. O historico (buscas, salvamentos,
pedidos e ajustes) e as PLACAS PENDENTES ficam num documento a parte, compartilhavel
(placas_compartilhado.json): aponte todas as copias/versoes do programa para o mesmo
arquivo (pasta do Drive/OneDrive/rede) e elas passam a dividir o historico e a lista
de pendencias. Ao fim de cada busca o programa informa as placas NAO encontradas.

Instalacao (uma vez):
    python -m pip install pillow numpy opencv-python rapidocr onnxruntime pyautogui "fast-alpr[onnx]"
(opcional, so para atalho em outros sistemas: pynput)

Uso:
    python localizador_placas.py

Seguranca: para interromper a qualquer momento leve o mouse ate o canto
superior esquerdo da tela ou clique em "Parar".
"""
import csv
import getpass
import hashlib
import io
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unicodedata
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta



def _log_path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "LocalizadorPlacas")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = tempfile.gettempdir()
    return os.path.join(d, "erro_inicial.txt")


def _fatal(title, text):
    """Mostra o erro de um jeito que nao some (a janela preta fechando sozinha): no console,
    num arquivo (erro_inicial.txt) e numa caixa de mensagem."""
    full = (f"{title}\n\n{text}\n\nPython: {sys.version}\nExecutavel: {sys.executable}\n"
            f"Arquivo do erro: {_log_path()}\n")
    print("\n" + full)
    try:
        with open(_log_path(), "w", encoding="utf-8") as f:
            f.write(full)
    except OSError:
        pass
    try:
        import tkinter as _tk
        from tkinter import messagebox as _mb

        root = _tk.Tk()
        root.withdraw()
        _mb.showerror(title, text)
        root.destroy()
    except Exception:
        pass
    try:
        input("Pressione Enter para fechar...")
    except Exception:
        pass


if sys.version_info < (3, 8):
    _fatal("Localizador de Placas", "Este programa precisa do Python 3.8 ou mais novo (recomendado: 3.12).")
    raise SystemExit(1)

try:
    import numpy as np
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    from PIL import Image, ImageDraw, ImageGrab, ImageOps, ImageTk
except Exception as _e:   # componente essencial ausente ou quebrado
    _name = (getattr(_e, "name", "") or "").split(".")[0]
    if "tkinter" in (_name + str(_e)).lower() or "tcl" in str(_e).lower():
        _txt = ("O Python instalado nao tem o tkinter (a janela do programa).\n\n"
                "Reinstale o Python em python.org e, no instalador, mantenha marcada a opcao "
                "\"tcl/tk and IDLE\".")
    else:
        _pip = {"PIL": "pillow", "numpy": "numpy"}.get(_name, _name or "pillow numpy")
        _txt = (f"Falta um componente essencial ({_name or type(_e).__name__}): {_e}\n\nInstale com:\n"
                f'    "{sys.executable}" -m pip install --upgrade pillow numpy\n\n'
                f"(componente: {_pip})\n\nOu abra o programa por abrir_localizador.bat /reparar (Python 3.12).\n"
                "Se o erro continuar, rode o diagnostico_localizador.py.")
    _fatal("Localizador de Placas — nao foi possivel abrir", _txt)
    raise SystemExit(1)

try:  # visao computacional (vem junto com o rapidocr / fast-alpr)
    import cv2
except Exception:
    cv2 = None

try:  # fotos HEIC do iPhone (opcional: pip install pillow-heif)
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:
    pass

# Evita tela borrada e coordenadas erradas em monitores com escala (Windows)
if sys.platform.startswith("win"):
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic"}
MAX_SIDE = 2800        # lado maior da foto na analise
GENERAL_SIDE = 2000    # lado maior para o OCR geral
MIN_SCORE = 0.4        # confianca minima do OCR geral
COUNTDOWN = 5          # segundos para clicar na foto aberta antes de comecar
MAX_SHOTS = 5000       # limite de seguranca de fotos por varredura
END_SAME = 5           # fotos iguais seguidas = fim da galeria / Drive sem foco
MAX_DL_ERRORS = 3      # downloads seguidos que nao apareceram para parar
CHANGE_THR = 3.0       # diferenca (0-255) que indica "a foto da tela trocou"
SAME_IMG = 0.5         # diferenca abaixo da qual duas capturas sao a MESMA foto
NO_PLATE = "SEM PLACA"  # grupo das fotos adicionadas sem placa solicitada

# Modelos do fast-alpr, do melhor para o mais leve: usa o primeiro que existir
DET_MODELS = ["yolo-v9-s-608-license-plate-end2end",
              "yolo-v9-t-640-license-plate-end2end",
              "yolo-v9-t-384-license-plate-end2end"]
OCR_MODELS = ["cct-s-v2-global-model", "cct-xs-v2-global-model",
              "cct-s-v1-global-model", "cct-xs-v1-global-model"]

# Etapas de leitura por nivel de precisao (para na primeira que achar leitura exata)
PRECISION = {"Rápida": ("plate1",),
             "Normal": ("plate1", "plate2", "general"),
             "Máxima": ("plate1", "plate2", "plate3", "general")}
VARIANTS = {"plate1": ["orig"],
            "plate2": ["orig", "flat", "clahe", "rot-8", "rot+8"],
            "plate3": ["orig", "flat", "clahe", "flatclahe", "sharp",
                       "rot-8", "rot+8", "rot-14", "rot+14", "shear-", "shear+"]}
# Semelhanca entre fotos seguidas: (correlacao de cor minima, pontos em comum no mesmo
# angulo, pontos em comum em angulos diferentes)
SIM_LEVELS = {"Desligado": None, "Flexível": (0.70, 8, 14), "Normal": (0.80, 15, 20),
              "Rigoroso": (0.90, 25, 32)}
METHODS = ["Clicar no botão marcado", "Atalho Shift+D (Google Fotos)"]
DIRS = ["Da mais recente para a mais antiga (→)", "Da mais antiga para a mais recente (←)"]


class FatalError(RuntimeError):
    """Erro que nao adianta repetir (ex.: OCR nao instalado)."""


def ocr_missing_msg(errors):
    novo = (f"Seu Python e o {sys.version.split()[0]}: versoes 3.13 ou mais novas ainda podem nao ter os "
            "pacotes de OCR.\n" if sys.version_info >= (3, 13) else "")
    return (
        "Nenhum motor de OCR encontrado.\n\n"
        "SOLUCAO RAPIDA: abra o programa por abrir_localizador.bat (na mesma pasta). Ele prepara, so na\n"
        "primeira vez, um ambiente com o Python 3.12 e instala tudo. Se ja foi feito e deu problema:\n"
        "abrir_localizador.bat /reparar\n"
        + novo + "\n"
        "Ou instale a mao:\n"
        "Instale com este comando (usa o mesmo Python que abriu o programa):\n"
        f'    "{sys.executable}" -m pip install pillow numpy opencv-python rapidocr onnxruntime\n\n'
        "Depois feche e abra o programa de novo.\n\n"
        f"Python em uso: {sys.version.split()[0]}\n"
        "Detalhes:\n  " + "\n  ".join(errors)
    )


# ----------------------------------------------------------------------------
# Placas: normalizacao e busca aproximada (so as placas solicitadas)
# ----------------------------------------------------------------------------
# Letras/numeros que o OCR costuma confundir (custo zero na comparacao)
CONFUSAO = str.maketrans({"O": "0", "Q": "0", "I": "1", "L": "1",
                          "S": "5", "B": "8", "Z": "2"})


def norm(s):
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def parse_plates(text):
    out = []
    for tok in re.split(r"[\n,;]+", text.upper()):
        n = norm(tok)
        if n and n not in out:
            out.append(n)
    return out


def norm_group(text):
    """Nome de grupo: placa sem separadores (ABC-1D23 -> ABC1D23) ou texto livre."""
    t = " ".join(str(text).upper().split())
    n = norm(t)
    return n if (5 <= len(n) <= 8 and " " not in t) else t


# Grupos de caracteres parecidos (custo menor que um erro comum)
SOFT_GROUPS = ["0OQDC", "6GC", "4A", "7T1", "UV", "HMN", "EF", "83B", "2Z", "5S", "PR", "KX"]
SOFT = {}
for _i, _g in enumerate(SOFT_GROUPS):
    for _c in _g:
        SOFT.setdefault(_c, set()).add(_i)


def sub_cost(a, b):
    if a == b or a.translate(CONFUSAO) == b.translate(CONFUSAO):
        return 0.0
    if SOFT.get(a, set()) & SOFT.get(b, set()):
        return 0.4
    return 1.0


def approx_cost(pattern, text):
    """Menor custo para encontrar `pattern` dentro de `text` (texto extra nas
    pontas e gratis). Troca de caractere parecido = 0 a 0,4; outra troca, falta
    ou sobra de caractere = 1. Devolve (custo, posicao_final_no_texto)."""
    m, n = len(pattern), len(text)
    prev = [0.0] * (n + 1)
    for i in range(1, m + 1):
        cur = [float(i)] + [0.0] * n
        pc = pattern[i - 1]
        for j in range(1, n + 1):
            cur[j] = min(prev[j] + 1.0, cur[j - 1] + 1.0,
                         prev[j - 1] + sub_cost(pc, text[j - 1]))
        prev = cur
    j = min(range(n + 1), key=lambda k: prev[k])
    return prev[j], j


def find_requested(items, requested, tol=1.0):
    """items = [(texto, cx, cy, altura)]. Devolve, para cada placa solicitada
    encontrada, (placa, cx, cy, altura, texto_lido, custo). Aceita leituras com
    ate `tol` de diferenca (sombra, amassado, letra parecida)."""
    segs = [(norm(t), cx, cy, h) for t, cx, cy, h in items if norm(t)]
    cands = list(segs)
    for a, b in zip(segs, segs[1:]):   # placa partida em dois trechos vizinhos
        hh = max(a[3], b[3])
        if abs(a[2] - b[2]) < hh and 0 < b[1] - a[1] < 8 * hh:
            cands.append((a[0] + b[0], a[1], a[2], a[3]))
    best = {}
    for plate in requested:
        for text, cx, cy, h in cands:
            if len(text) < len(plate) - 1:
                continue
            cost, j = approx_cost(plate, text)
            if cost <= tol + 1e-9 and (plate not in best or cost < best[plate][5]):
                read = text[max(0, j - len(plate)):j]
                best[plate] = (plate, cx, cy, h, read, cost)
    return list(best.values())


# ----------------------------------------------------------------------------
# Atalho de teclado
# ----------------------------------------------------------------------------
VK_NAMES = {"insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
            "pageup": 0x21, "pagedown": 0x22, "space": 0x20, "enter": 0x0D,
            "tab": 0x09, "pause": 0x13, "scrolllock": 0x91, "+": 0xBB,
            "num+": 0x6B, "num-": 0x6D, "num*": 0x6A, "num/": 0x6F, "num.": 0x6E}


def parse_hotkey_vk(cfg):
    """Codigo de tecla virtual do Windows para o atalho digitado (num0..num9,
    f1..f24, letras, digitos, insert, home...). None se nao reconhecer."""
    c = (cfg or "").strip().lower()
    if not c:
        return None
    m = re.fullmatch(r"num([0-9])", c)
    if m:
        return 0x60 + int(m.group(1))
    m = re.fullmatch(r"f([0-9]{1,2})", c)
    if m and 1 <= int(m.group(1)) <= 24:
        return 0x70 + int(m.group(1)) - 1
    if c in VK_NAMES:
        return VK_NAMES[c]
    if len(c) == 1 and c.isalnum():
        return ord(c.upper())
    return None


def key_matches(cfg, ch, name, vk):
    """A tecla pressionada (pynput / Tk) e a do atalho?"""
    cfg = (cfg or "").strip().lower()
    if not cfg:
        return False
    want = parse_hotkey_vk(cfg)
    if vk is not None and want is not None and vk == want:
        return True
    if cfg.startswith("num") and len(cfg) > 3:   # numpad so por codigo de tecla
        return False
    if len(cfg) == 1:
        return bool(ch) and ch.lower() == cfg
    return (name or "").lower() == cfg


class WinHotkey(threading.Thread):
    """Atalho GLOBAL do Windows (RegisterHotKey): funciona com o Drive em
    primeiro plano e a tecla nao chega ao navegador."""

    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312

    def __init__(self, get_cfg, on_fire, on_error):
        super().__init__(daemon=True)
        self.get_cfg, self.on_fire, self.on_error = get_cfg, on_fire, on_error
        self.stop = threading.Event()

    def run(self):
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        msg = wintypes.MSG()
        current, last = None, 0.0
        while not self.stop.is_set():
            cfg = self.get_cfg()
            if cfg != current:
                if current:
                    user32.UnregisterHotKey(None, 1)
                current = cfg
                if cfg:
                    vk = parse_hotkey_vk(cfg)
                    if vk is None:
                        self.on_error(f"Tecla de atalho '{cfg}' não reconhecida (ex.: num0, f8, insert).")
                    elif not user32.RegisterHotKey(None, 1, self.MOD_NOREPEAT, vk):
                        self.on_error(f"A tecla '{cfg}' já é usada por outro programa. Troque a tecla do atalho.")
            while user32.PeekMessageW(ctypes.byref(msg), None, self.WM_HOTKEY, self.WM_HOTKEY, 1):
                if msg.message == self.WM_HOTKEY and time.time() - last > 0.5:
                    last = time.time()
                    self.on_fire()
            time.sleep(0.03)
        if current:
            user32.UnregisterHotKey(None, 1)


# ----------------------------------------------------------------------------
# Datas lidas na tela / nos arquivos
# ----------------------------------------------------------------------------
MESES = {"jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4,
         "mai": 5, "may": 5, "jun": 6, "jul": 7, "ago": 8, "aug": 8,
         "set": 9, "sep": 9, "out": 10, "oct": 10, "nov": 11, "dez": 12,
         "dec": 12}
RE_NUM = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})\b")
RE_PT = re.compile(r"\b(\d{1,2})\s*(?:de\s+)?([a-z]{3,9})\.?(?:\s*(?:de\s+)?(\d{4}))?\b")
RE_EN = re.compile(r"\b([a-z]{3,9})\.?\s+(\d{1,2})(?:,?\s*(\d{4}))?\b")


def strip_acc(s):
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


def _mk(y, m, d, today):
    try:
        if y is None:
            y = today.year
            if date(y, m, d) > today:
                y -= 1
        return date(y, m, d)
    except ValueError:
        return None


def parse_date_text(text, today):
    """Reconhece '27/10/2026', '27 de out. de 2026', '27 de out.', 'Oct 27,
    2026', 'Hoje', 'Ontem'. Sem ano = ano atual (ou o anterior se cair no futuro)."""
    t = strip_acc(str(text).lower().strip())
    if t in ("hoje", "today"):
        return today
    if t in ("ontem", "yesterday"):
        return today - timedelta(days=1)
    m = RE_NUM.search(t)
    if m:
        y = int(m.group(3))
        return _mk(y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(1)), today)
    m = RE_PT.search(t)
    if m and m.group(2)[:3] in MESES:
        y = int(m.group(3)) if m.group(3) else None
        return _mk(y, MESES[m.group(2)[:3]], int(m.group(1)), today)
    m = RE_EN.search(t)
    if m and m.group(1)[:3] in MESES:
        y = int(m.group(3)) if m.group(3) else None
        return _mk(y, MESES[m.group(1)[:3]], int(m.group(2)), today)
    return None


def parse_limit(text):
    t = text.strip()
    if not t:
        return None
    for f in ("%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            pass
    raise ValueError(t)


def topmost_date(items, today):
    """Data do texto mais alto (menor y) entre os trechos lidos, ou None."""
    found = []
    for t, _cx, cy, _h in items:
        d = parse_date_text(t, today)
        if d and d <= today:
            found.append((cy, d))
    return min(found)[1] if found else None


def exif_datetime(path):
    """Data e hora de captura gravadas na foto (EXIF) ou None."""
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            val = None
            try:
                val = ex.get_ifd(0x8769).get(36867)  # DateTimeOriginal
            except Exception:
                pass
            val = val or ex.get(306)                 # DateTime
            if val:
                return datetime.strptime(str(val).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    return None


def exif_date(path):
    d = exif_datetime(path)
    return d.date() if d else None


def photo_date(path):
    """Data da foto (EXIF); se nao houver, data de modificacao do arquivo."""
    return exif_datetime(path) or datetime.fromtimestamp(os.path.getmtime(path))


# ----------------------------------------------------------------------------
# Imagens, nomes e arquivos
# ----------------------------------------------------------------------------
def shrink(im, side=MAX_SIDE):
    w, h = im.size
    m = max(w, h)
    if m > side:
        k = side / m
        im = im.resize((int(w * k), int(h * k)), Image.LANCZOS)
    return im


def load_photo(path):
    """(imagem RGB reduzida, tamanho original) ja corrigida pela orientacao EXIF."""
    im = Image.open(path)
    im = ImageOps.exif_transpose(im).convert("RGB")
    return shrink(im, MAX_SIDE), im.size


def fmt_dt(dt, date_only=False):
    if dt is None:
        return "—"
    return dt.strftime("%d/%m/%Y" if date_only else "%d/%m/%Y %H:%M")


def crop_thumb(img, cx, cy, h):
    """Recorte da foto em volta da placa, para a miniatura."""
    w, hh = max(160, int(14 * h)), max(115, int(10 * h))
    x1 = int(min(max(0, cx - w / 2), max(0, img.width - w)))
    y1 = int(min(max(0, cy - hh / 2), max(0, img.height - hh)))
    t = img.crop((x1, y1, min(img.width, x1 + w), min(img.height, y1 + hh)))
    t.thumbnail((90, 70))
    return t


def clean_name(name, ext):
    name = name.strip()
    if name.lower().endswith(ext.lower()):
        name = name[: -len(ext)]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    return name.strip(" .")


def unique_name(base, ext, counts, used):
    """Primeiro arquivo fica com o nome; os seguintes recebem -1, -2, ..."""
    key = (base + ext).lower()
    n = counts.get(key, 0)
    while True:
        cand = f"{base}{ext}" if n == 0 else f"{base}-{n}{ext}"
        if cand.lower() not in used:
            break
        n += 1
    counts[key] = n + 1
    used.add(cand.lower())
    return cand


def file_hash(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------------------
# Configuracao, historico e relatorios
# ----------------------------------------------------------------------------
APP_NAME = "LocalizadorPlacas"
PROGRAM_VERSION = "2026.11"
SHARED_NAME = "placas_compartilhado.json"
SHARED_FORMAT = "localizador-placas-compartilhado"
# variaveis da interface gravadas na configuracao
CONFIG_VARS = ("src", "folder_var", "sub_var", "limit_var", "settle_var", "tol_var", "prec_var",
               "sim_var", "window_var", "endsame_var", "method_var", "dir_var", "dlfolder_var",
               "dest_var", "hotkey_var", "hotkey_key", "report_var", "shared_var")


def data_dir():
    base = (os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME")
            or os.path.join(os.path.expanduser("~"), ".config"))
    d = os.path.join(base, APP_NAME)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = tempfile.gettempdir()
    return d


def load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def append_jsonl(path, obj):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def read_jsonl(path):
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        pass
    except OSError:
        pass
    return out


def open_folder(path):
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def fmt_iso(s):
    try:
        return datetime.fromisoformat(s).strftime("%d/%m/%Y %H:%M")
    except Exception:
        return str(s or "")


def plate_status(items, req):
    """(encontradas {placa: [fotos do grupo]}, nao_encontradas [placas]). Placa encontrada
    = pelo menos uma foto em que ela foi LIDA (fotos agrupadas por semelhanca nao bastam)."""
    read = {r["plate"] for r in items if r["plate"] in req and not r.get("assoc")}
    found = {p: [r for r in items if r["plate"] == p] for p in req if p in read}
    return found, [p for p in req if p not in read]


def result_row(r):
    path = r.get("path") or ""
    return {"arquivo": os.path.basename(path) if path else "", "caminho": path,
            "data": fmt_dt(r.get("dt"), r.get("date_only", True)), "leitura": r.get("read") or "",
            "tipo": "semelhança" if r.get("assoc") else "placa", "origem": r.get("origin", "")}


def history_rows(rec):
    """Linhas para CSV de um registro de busca: uma por foto + uma por placa nao encontrada."""
    rows = []
    for p in rec.get("placas", []):
        fotos = (rec.get("encontradas") or {}).get(p)
        if not fotos:
            rows.append([p, "NÃO ENCONTRADA", "", "", "", "", ""])
        for x in fotos or []:
            rows.append([p, "encontrada", x.get("arquivo", ""), x.get("data", ""),
                         x.get("leitura", ""), x.get("tipo", ""), x.get("origem", "")])
    return rows


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Placa", "Situação", "Arquivo", "Data", "Leitura", "Tipo", "Origem"])
        w.writerows(rows)


def new_id():
    return uuid.uuid4().hex


def who():
    try:
        return f"{socket.gethostname()}/{getpass.getuser()}"
    except Exception:
        return "desconhecido"


def rec_time(r):
    return str(r.get("fim") or r.get("quando") or r.get("inicio") or "")


def ensure_id(r):
    """Registro sem id (versao antiga) ganha um id calculado do conteudo: o mesmo
    registro vira sempre o mesmo id, em qualquer copia do programa."""
    if not r.get("id"):
        raw = json.dumps(r, sort_keys=True, ensure_ascii=False, default=str)
        r["id"] = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:32]
    return r


def load_local(path):
    """Historico local (caixa de saida): garante id e origem em todos os registros."""
    recs, changed = read_jsonl(path), False
    for r in recs:
        if not isinstance(r, dict):
            continue
        if not r.get("origem"):
            r["origem"] = who()
            changed = True
        if not r.get("id"):
            ensure_id(r)
            changed = True
    recs = [r for r in recs if isinstance(r, dict)]
    if changed:
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                for r in recs:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            os.replace(tmp, path)
        except OSError:
            pass
    return recs


def pending_state(recs):
    """Situacao de cada placa pedida, refazendo a linha do tempo de TODAS as copias:
    pedida (busca ou pedido) -> pendente; lida em alguma busca -> encontrada; ajuste
    manual 'resolvida'/'removida' -> fechada; 'reaberta' -> pendente de novo.
    Devolve {placa: {estado, pedida_em, pedida_por, buscas, ultima}}."""
    ev = {}

    def add(p, t, kind, r):
        if p:
            ev.setdefault(p, []).append((str(t or ""), {"pedida": 0, "encontrada": 1}.get(kind, 2), kind, r))

    for r in recs:
        tipo = r.get("tipo")
        if tipo == "busca":
            for p in r.get("placas", []):
                add(p, r.get("inicio"), "pedida", r)
            for p, rows in (r.get("encontradas") or {}).items():
                if any(x.get("tipo") == "placa" for x in rows):
                    add(p, r.get("fim") or r.get("inicio"), "encontrada", r)
        elif tipo == "pedido":
            for p in r.get("placas", []):
                add(p, r.get("quando"), "pedida", r)
        elif tipo == "ajuste":
            add(r.get("placa"), r.get("quando"), r.get("acao"), r)
    out = {}
    for p, evs in ev.items():
        evs.sort(key=lambda e: (e[0], e[1]))
        state, first, by, n, last = None, None, "", 0, None
        for t, _o, kind, r in evs:
            if kind == "pedida":
                n += 1
                last = t
                if first is None:
                    first, by = t, r.get("origem", "")
                if state is None:
                    state = "pendente"
            elif kind == "encontrada":
                state = "encontrada"
            elif kind in ("resolvida", "removida"):
                state = "fechada"
            elif kind == "reaberta":
                state = "pendente"
        if state:
            out[p] = {"estado": state, "pedida_em": first, "pedida_por": by, "buscas": n, "ultima": last}
    return out


def pending_plates(recs):
    """Placas pendentes (pedidas e ainda nao encontradas), da mais antiga para a mais nova."""
    st = pending_state(recs)
    return [p for p, i in sorted(st.items(), key=lambda kv: kv[1]["pedida_em"] or "")
            if i["estado"] == "pendente"]


class SharedDoc:
    """Documento JSON compartilhado entre varias copias e versoes do programa.
    - Cada registro tem um id unico; ao gravar, o programa le o documento, SOMA o que
      falta (nunca apaga nada de outras copias) e troca o arquivo de uma vez (atomico).
    - Um arquivo de bloqueio evita duas copias gravando ao mesmo tempo.
    - Copias de conflito criadas pelo Drive/OneDrive/Dropbox (ex.: 'nome (1).json')
      tambem sao lidas e unidas.
    - Campos desconhecidos (de outras versoes) sao preservados."""

    def __init__(self, path):
        self.path = os.path.abspath(path)

    def candidates(self):
        d, base = os.path.split(self.path)
        stem = os.path.splitext(base)[0]
        out = [self.path] if os.path.isfile(self.path) else []
        try:
            for f in sorted(os.listdir(d)):
                full = os.path.join(d, f)
                if (full != self.path and f.startswith(stem) and f.lower().endswith(".json")
                        and os.path.isfile(full)):
                    out.append(full)
        except OSError:
            pass
        return out

    def read(self):
        """Une o documento e as copias de conflito. Devolve {id: registro}."""
        recs = {}
        for f in self.candidates():
            doc = load_json(f, None)
            items = doc.get("registros") if isinstance(doc, dict) else (doc if isinstance(doc, list) else None)
            for r in items or []:
                if isinstance(r, dict):
                    ensure_id(r)
                    recs.setdefault(r["id"], r)
        return recs

    def _lock(self, timeout=10.0):
        lock = self.path + ".lock"
        t0 = time.time()
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, f"{who()} {time.time():.0f}".encode("utf-8", "replace"))
                finally:
                    os.close(fd)
                return lock
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(lock) > 30:   # bloqueio esquecido
                        os.remove(lock)
                        continue
                except OSError:
                    pass
                if time.time() - t0 > timeout:
                    return None
                time.sleep(0.2)
            except OSError:
                return None

    def _write(self, ordered):
        pend = pending_state(ordered)
        doc = {"formato": SHARED_FORMAT, "versao": 1,
               "atualizado_em": datetime.now().isoformat(timespec="seconds"),
               "atualizado_por": f"{who()} (v{PROGRAM_VERSION})",
               "placas_pendentes": [
                   {"placa": p, "pedida_em": i["pedida_em"], "pedida_por": i["pedida_por"], "buscas": i["buscas"]}
                   for p, i in sorted(pend.items(), key=lambda kv: kv[1]["pedida_em"] or "")
                   if i["estado"] == "pendente"],
               "registros": ordered}
        tmp = f"{self.path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1, default=str)
        for _ in range(8):   # o Windows nao troca o arquivo enquanto outra copia o le
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                time.sleep(0.3)
        os.replace(tmp, self.path)

    def merge_write(self, new_records):
        """Soma `new_records` ao documento (sem duplicar) e grava.
        Devolve (todos os registros em ordem, erro ou None)."""
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
        except OSError as e:
            return [], f"pasta inacessível ({e})"
        lock = self._lock()
        try:
            recs = self.read()
            added = 0
            for r in new_records:
                if isinstance(r, dict):
                    ensure_id(r)
                    if r["id"] not in recs:
                        recs[r["id"]] = r
                        added += 1
            ordered = sorted(recs.values(), key=rec_time)
            if added or not os.path.isfile(self.path):
                self._write(ordered)
            return ordered, None
        except Exception as e:
            return [], f"{type(e).__name__}: {e}"
        finally:
            if lock:
                try:
                    os.remove(lock)
                except OSError:
                    pass


def history_text(rec):
    L = []
    origem = rec.get("origem")
    head = (f"[origem: {origem}" + (f", programa v{rec['programa']}" if rec.get("programa") else "") + "]\n") if origem else ""
    if rec.get("tipo") == "pedido":
        return (head + f"PEDIDO em {fmt_iso(rec.get('quando'))}\nPlacas pedidas ({len(rec.get('placas', []))}): "
                + ", ".join(rec.get("placas", [])))
    if rec.get("tipo") == "ajuste":
        return head + f"AJUSTE em {fmt_iso(rec.get('quando'))}\nPlaca {rec.get('placa')}: marcada como {rec.get('acao')}."
    if head:
        L.append(head.rstrip())
    if rec.get("tipo") == "salvamento":
        L.append(f"SALVAMENTO em {fmt_iso(rec.get('quando'))}")
        L.append(f"Destino: {rec.get('destino', '')}")
        arq = rec.get("arquivos", [])
        L.append(f"{len(arq)} arquivo(s):")
        for a in arq:
            L.append(f"  {os.path.basename(a.get('arquivo', ''))}   (grupo {a.get('grupo', '')}, {a.get('data', '')})")
        if rec.get("nao_encontradas"):
            L.append("\nPlacas solicitadas SEM foto: " + ", ".join(rec["nao_encontradas"]))
        return "\n".join(L)
    L.append(f"BUSCA — início {fmt_iso(rec.get('inicio'))}, fim {fmt_iso(rec.get('fim'))}")
    L.append(f"Modo: {rec.get('modo', '')}" + (f" ({rec['pasta']})" if rec.get("pasta") else "")
             + (f", direção: {rec['direcao']}" if rec.get("direcao") else ""))
    L.append(f"Data limite: {rec.get('limite') or '—'} | tolerância {rec.get('tolerancia')}, "
             f"precisão {rec.get('precisao')}, agrupar {rec.get('agrupar')}")
    L.append(f"Fotos lidas: {rec.get('fotos_lidas', 0)} | fotos na lista: {rec.get('fotos_listadas', 0)}")
    L.append(f"Como terminou: {rec.get('motivo', '')}")
    req = rec.get("placas", [])
    found = rec.get("encontradas") or {}
    L.append(f"\nPlacas solicitadas ({len(req)}): " + ", ".join(req))
    L.append(f"\nENCONTRADAS ({len([p for p in req if p in found])}):")
    for p in req:
        if p in found:
            L.append(f"  {p} — {len(found[p])} foto(s): " + ", ".join(x.get("arquivo", "") or "?" for x in found[p]))
    nao = rec.get("nao_encontradas") or []
    L.append(f"\nNÃO ENCONTRADAS ({len(nao)}): " + (", ".join(nao) if nao else "nenhuma"))
    return "\n".join(L)


def not_found_text(rec):
    """Aviso mostrado ao fim da busca."""
    req, nao = rec.get("placas", []), rec.get("nao_encontradas", [])
    if not nao:
        return f"Todas as {len(req)} placa(s) solicitada(s) foram encontradas."
    txt = (f"Placas encontradas: {len(req) - len(nao)} de {len(req)}.\n\n"
           f"NÃO encontradas ({len(nao)}):\n    " + "\n    ".join(nao))
    if str(rec.get("motivo", "")).startswith(("Parado", "Interrompido")):
        txt += "\n\n(A busca foi interrompida: essas placas podem estar em fotos ainda não lidas.)"
    txt += ("\n\nDicas: rode também na direção oposta, use Precisão Máxima ou aumente a tolerância. "
            "O botão Histórico permite carregar estas placas de novo como solicitadas.")
    return txt


def build_report(req, found, nao, saved, dest):
    L = [f"RELATÓRIO DA BUSCA — {datetime.now():%d/%m/%Y %H:%M}", f"Pasta das fotos salvas: {dest}", ""]
    L.append(f"Placas solicitadas ({len(req)}): " + (", ".join(req) if req else "—"))
    L.append(f"\nENCONTRADAS ({len(found)}):")
    for p, fotos in found.items():
        L.append(f"  {p} — {len(fotos)} foto(s) na lista")
    L.append(f"\nNÃO ENCONTRADAS ({len(nao)}): " + (", ".join(nao) if nao else "nenhuma"))
    L.append(f"\nFotos salvas ({len(saved)}):")
    for a in saved:
        L.append(f"  {os.path.basename(a['arquivo'])}   ← grupo {a['grupo']}  ({a.get('data', '')})")
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------------
# Realce de imagem, variantes de leitura e caixas
# ----------------------------------------------------------------------------
def to_bgr(pil):
    return np.ascontiguousarray(np.asarray(pil.convert("RGB"))[:, :, ::-1])


def to_pil(bgr):
    return Image.fromarray(np.ascontiguousarray(bgr[:, :, ::-1]))


def _gray3(g):
    return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)


def enhance_one(bgr, name):
    """flat = sombra removida; clahe = contraste local; flatclahe = os dois;
    sharp = mais nitidez."""
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    if name == "sharp":
        return _gray3(cv2.addWeighted(g, 1.8, cv2.GaussianBlur(g, (0, 0), 1.5), -0.8, 0))
    if name == "clahe":
        return _gray3(cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4)).apply(g))
    h, w = g.shape
    bg = cv2.GaussianBlur(g, (0, 0), max(3.0, min(h, w) / 6.0))
    flat = cv2.normalize(cv2.divide(g, bg, scale=140), None, 0, 255, cv2.NORM_MINMAX)
    if name == "flat":
        return _gray3(flat)
    return _gray3(cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4)).apply(flat))


def rotate(bgr, angle):
    h, w = bgr.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(bgr, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def shear(bgr, k):
    """Desentorta placas vistas de lado (cisalhamento horizontal)."""
    h, w = bgr.shape[:2]
    m = np.float32([[1, k, -k * h / 2], [0, 1, 0]])
    return cv2.warpAffine(bgr, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def make_variant(crop, name):
    if name == "orig" or cv2 is None:
        return crop
    if name in ("flat", "clahe", "flatclahe", "sharp"):
        return enhance_one(crop, name)
    if name.startswith("rot"):
        return rotate(crop, float(name[3:]))
    if name.startswith("shear"):
        return shear(crop, -0.3 if name.endswith("-") else 0.3)
    return crop


def clahe_color(bgr):
    """Contraste local na luminosidade (clareia areas na sombra), mantendo as cores."""
    if cv2 is None:
        return bgr
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(lab[:, :, 0])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def upscale(bgr, min_h=96):
    """Amplia recortes pequenos e coloca uma borda, para o OCR geral ler melhor."""
    if cv2 is None:
        return bgr
    h, w = bgr.shape[:2]
    if h < min_h:
        bgr = cv2.resize(bgr, (max(1, int(w * min_h / h)), min_h), interpolation=cv2.INTER_CUBIC)
    return cv2.copyMakeBorder(bgr, 12, 12, 12, 12, cv2.BORDER_REPLICATE)


def _inter(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy


def iou(a, b):
    inter = _inter(a, b)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def merge_boxes(boxes, thr=0.4):
    """Junta caixas repetidas (mesma placa vista em varias passadas/recortes)."""
    out = []
    for b in sorted(boxes, key=lambda b: -(b[2] - b[0]) * (b[3] - b[1])):
        area = (b[2] - b[0]) * (b[3] - b[1])
        if all(iou(b, o) < thr and (area <= 0 or _inter(b, o) / area < 0.6) for o in out):
            out.append(b)
    return out


def padded_crop(bgr, box):
    H, W = bgr.shape[:2]
    x1, y1, x2, y2 = box
    px, py = int((x2 - x1) * 0.12) + 2, int((y2 - y1) * 0.18) + 2
    crop = bgr[max(0, y1 - py):min(H, y2 + py), max(0, x1 - px):min(W, x2 + px)]
    return crop if crop.size else None


def box_center(box):
    x1, y1, x2, y2 = box
    return (x1 + x2) / 2, (y1 + y2) / 2, (y2 - y1) * 0.5


# ----------------------------------------------------------------------------
# Semelhanca entre fotos (mesmo carro, mesma cena)
# ----------------------------------------------------------------------------
def yellow_mask(hsv):
    """Pixels amarelos (o guincho) com uma margem: sao iguais em todos os servicos e
    nao devem contar para decidir se e o mesmo carro."""
    y = ((hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 38) & (hsv[:, :, 1] > 100)
         & (hsv[:, :, 2] > 100)).astype(np.uint8)
    return cv2.dilate(y, np.ones((15, 15), np.uint8))


def ring_yellow(bgr, box):
    """Fracao de amarelo em volta da caixa: placa em cima do amarelo = placa do guincho."""
    H, W = bgr.shape[:2]
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    X1, Y1, X2, Y2 = max(0, x1 - int(w * 0.6)), max(0, y1 - int(h * 1.2)), \
        min(W, x2 + int(w * 0.6)), min(H, y2 + int(h * 1.2))
    hsv = cv2.cvtColor(bgr[Y1:Y2, X1:X2], cv2.COLOR_BGR2HSV)
    y = ((hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 38) & (hsv[:, :, 1] > 100)
         & (hsv[:, :, 2] > 100))
    keep = np.ones(y.shape, bool)
    keep[max(0, y1 - Y1):y2 - Y1, max(0, x1 - X1):x2 - X1] = False
    return float(y[keep].mean()) if keep.any() else 0.0


def visual_signature(img, size):
    """Cor + pontos de interesse da foto, para comparar fotos seguidas: ORB (mesmo
    angulo) e SIFT sem o guincho (carro visto de outro angulo, mesmo lugar)."""
    if cv2 is None:
        return None
    bgr = to_bgr(shrink(img, 640))
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    def hist(mask=None):
        h = cv2.calcHist([hsv], [0, 1, 2], mask, [12, 4, 4], [0, 180, 0, 256, 0, 256])
        return cv2.normalize(h, h, 1.0, 0.0, cv2.NORM_L1).flatten().astype(np.float32)

    ymask = yellow_mask(hsv)
    kp, des = cv2.ORB_create(nfeatures=1200).detectAndCompute(gray, None)
    sig = {"size": tuple(size), "hist": hist(), "hist2": hist((1 - ymask) * 255),
           "pts": np.float32([k.pt for k in kp]) if kp else np.zeros((0, 2), np.float32),
           "des": des, "spts": None, "sdes": None}
    if hasattr(cv2, "SIFT_create"):
        sk, sd = cv2.SIFT_create(nfeatures=1500).detectAndCompute(gray, (1 - ymask) * 255)
        if sk:
            sig["spts"], sig["sdes"] = np.float32([k.pt for k in sk]), sd
    return sig


def scene_score(a, b):
    """Compara duas fotos: correlacao de cor (com e sem o guincho), pontos ORB em comum
    (mesmo angulo) e pontos SIFT consistentes (angulos diferentes)."""
    out = {"corr": float(cv2.compareHist(a["hist"], b["hist"], cv2.HISTCMP_CORREL)),
           "corr2": float(cv2.compareHist(a["hist2"], b["hist2"], cv2.HISTCMP_CORREL)),
           "orb": 0, "sift": 0}
    try:
        if a["des"] is not None and b["des"] is not None and len(a["des"]) >= 8 and len(b["des"]) >= 8:
            good = []
            for pair in cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a["des"], b["des"], k=2):
                if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance:
                    good.append(pair[0])
            if len(good) >= 4:
                pa = np.float32([a["pts"][g.queryIdx] for g in good])
                pb = np.float32([b["pts"][g.trainIdx] for g in good])
                m_, mask = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC,
                                                       ransacReprojThreshold=6.0)
                out["orb"] = int(np.count_nonzero(mask)) if (m_ is not None and mask is not None) else 0
    except cv2.error:
        pass   # caso degenerado do OpenCV: conta como "sem pontos em comum"
    try:
        if a.get("sdes") is not None and b.get("sdes") is not None \
                and len(a["sdes"]) >= 8 and len(b["sdes"]) >= 8:
            good = []
            for pair in cv2.BFMatcher(cv2.NORM_L2).knnMatch(a["sdes"], b["sdes"], k=2):
                if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance:
                    good.append(pair[0])
            if len(good) >= 8:
                pa = np.float32([a["spts"][g.queryIdx] for g in good])
                pb = np.float32([b["spts"][g.trainIdx] for g in good])
                f_, mask = cv2.findFundamentalMat(pa, pb, cv2.FM_RANSAC, 2.0, 0.99)
                # (so conta se o OpenCV achou uma matriz valida; a mascara pode vir com lixo)
                out["sift"] = int(np.count_nonzero(mask)) if (f_ is not None and mask is not None) else 0
    except cv2.error:
        pass
    return out


def size_close(a, b, tol=0.03):
    return all(abs(x - y) <= tol * max(y, 1) for x, y in zip(a, b))


# ----------------------------------------------------------------------------
# OCR geral (RapidOCR / Tesseract)
# ----------------------------------------------------------------------------
class OCREngine:
    def __init__(self):
        self.kind = None
        self.errors = []
        for kind in ("rapid_old", "rapid_new", "tess"):
            try:
                self._load(kind)
                # teste rapido: falhas "preguicosas" (ex.: onnxruntime ausente)
                self.kind = kind
                self.items(Image.new("RGB", (96, 48), "white"))
                return
            except Exception as e:
                self.errors.append(f"{kind}: {e}")
                self.kind = None

    def _load(self, kind):
        if kind == "rapid_old":      # pacote antigo (Python ate 3.12)
            from rapidocr_onnxruntime import RapidOCR

            self.eng = RapidOCR()
        elif kind == "rapid_new":    # pacote novo (Python 3.13+)
            from rapidocr import RapidOCR

            self.eng = RapidOCR()
        else:
            import pytesseract

            pytesseract.get_tesseract_version()
            self.pt = pytesseract

    @staticmethod
    def _stats(box):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        return sum(xs) / len(xs), sum(ys) / len(ys), max(ys) - min(ys)

    def items(self, img):
        """Lista de (texto, cx, cy, altura) com a posicao de cada trecho lido."""
        out = []
        if self.kind in ("rapid_old", "rapid_new"):
            arr = np.ascontiguousarray(np.asarray(img.convert("RGB"))[:, :, ::-1])
            if self.kind == "rapid_old":
                res, _ = self.eng(arr)
                for box, t, s in (res or []):
                    if float(s) >= MIN_SCORE:
                        out.append((t, *self._stats(box)))
            else:
                o = self.eng(arr)
                if o.txts is not None and o.boxes is not None:
                    for box, t, s in zip(o.boxes, o.txts, o.scores):
                        if float(s) >= MIN_SCORE:
                            out.append((t, *self._stats(box)))
        elif self.kind == "tess":
            d = self.pt.image_to_data(img, config="--psm 11",
                                      output_type=self.pt.Output.DICT)
            for i, t in enumerate(d["text"]):
                if t.strip() and float(d["conf"][i]) >= 30:
                    h = d["height"][i]
                    out.append((t, d["left"][i] + d["width"][i] / 2,
                                d["top"][i] + h / 2, h))
        return out


# ----------------------------------------------------------------------------
# Leitor de placas dedicado (fast-alpr): detector YOLO + OCR de placas
# ----------------------------------------------------------------------------
class PlateDetector:
    """Detector de placas + OCR treinado em placas de varios paises (incluindo o
    padrao Mercosul). Usa o melhor modelo disponivel e, se possivel, DOIS leitores
    (os resultados dos dois sao comparados com as placas pedidas). Os modelos sao
    baixados na 1a vez."""

    def __init__(self):
        self.ok = False
        self.error = ""
        self.errors = []
        self.info = ""
        self.detector = None
        self.ocrs = []
        try:
            from fast_alpr import ALPR
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            return
        tried = []
        first = None
        for d in DET_MODELS:
            for o in OCR_MODELS:
                try:
                    first = (d, o, ALPR(detector_model=d, ocr_model=o))
                    break
                except Exception as e:
                    tried.append(f"{d}/{o}: {type(e).__name__}")
            if first:
                break
        if not first:
            self.error = "nenhum modelo pôde ser carregado (" + "; ".join(tried[:3]) + ")"
            return
        d, o, alpr = first
        self.detector = alpr.detector
        self.ocrs = [alpr.ocr]
        names = [o]
        for o2 in OCR_MODELS:       # 2o leitor (modelo diferente) para comparar
            if o2 == o or len(self.ocrs) >= 2:
                continue
            try:
                self.ocrs.append(ALPR(detector_model=d, ocr_model=o2).ocr)
                names.append(o2)
            except Exception:
                pass
        self.info = f"detector {d}; leitor(es) {', '.join(names)}"
        self.ok = True

    def detect(self, bgr):
        try:
            return [(int(b.x1), int(b.y1), int(b.x2), int(b.y2))
                    for b in (d.bounding_box for d in self.detector.predict(bgr))]
        except Exception as e:
            self.errors.append(f"{type(e).__name__}: {e}")
            return []

    def detect_tiles(self, bgr, n):
        """Detecta em n x n pedacos da foto (placas pequenas ficam maiores)."""
        H, W = bgr.shape[:2]
        if W < n * 200 or H < n * 150:
            return []
        tw, th = int(W / n * 1.3), int(H / n * 1.3)
        boxes = []
        for i in range(n):
            for j in range(n):
                x0 = int(min(max(0, j * W / n - 0.15 * W / n), W - tw))
                y0 = int(min(max(0, i * H / n - 0.15 * H / n), H - th))
                for a, b, c, d in self.detect(bgr[y0:y0 + th, x0:x0 + tw]):
                    boxes.append((a + x0, b + y0, c + x0, d + y0))
        return boxes

    def detect_stage(self, bgr, stage):
        if stage == "plate1":
            return self.detect(bgr)
        if stage == "plate2":
            return (self.detect(clahe_color(bgr)) if cv2 is not None else []) + self.detect_tiles(bgr, 2)
        return self.detect_tiles(bgr, 3)

    def read(self, bgr):
        """Textos lidos por cada leitor de placas no recorte."""
        out = []
        for ocr in self.ocrs:
            try:
                r = ocr.predict(bgr)
                t = (getattr(r, "text", "") or "") if r is not None else ""
            except Exception as e:
                self.errors.append(f"{type(e).__name__}: {e}")
                t = ""
            if t and t not in out:
                out.append(t)
        return out


# ----------------------------------------------------------------------------
# Download da foto aberta no navegador
# ----------------------------------------------------------------------------
class StopScan(Exception):
    """Encerra a varredura com uma mensagem (ex.: mouse no canto da tela)."""


def known_folder(guid):
    """Pasta especial do Windows pelo GUID (ex.: Downloads, mesmo redirecionada ao OneDrive)."""
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", wintypes.BYTE * 8)]

        u = uuid.UUID(guid)
        g = GUID(u.time_low, u.time_mid, u.time_hi_version, (wintypes.BYTE * 8)(*u.bytes[8:]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            val = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return val
    except Exception:
        pass
    return None


def default_download_folders(configured=None):
    """Pastas onde o navegador pode estar salvando: a escolhida primeiro, depois a pasta
    Downloads real do Windows, a configurada no Chrome/Edge/Brave e as usuais."""
    out = []

    def add(p):
        if p and os.path.isdir(p) and os.path.abspath(p) not in [os.path.abspath(x) for x in out]:
            out.append(os.path.abspath(p))

    add(configured)
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        add(known_folder("374DE290-123F-4565-9164-39C4925E467B"))      # Downloads
        local = os.environ.get("LOCALAPPDATA", "")
        for base in (("Google", "Chrome"), ("Microsoft", "Edge"), ("BraveSoftware", "Brave-Browser")):
            root = os.path.join(local, *base, "User Data")
            try:
                profiles = [d for d in os.listdir(root) if d == "Default" or d.startswith("Profile")]
            except OSError:
                continue
            for prof in profiles:
                try:
                    with open(os.path.join(root, prof, "Preferences"), encoding="utf-8") as f:
                        prefs = json.load(f)
                except Exception:
                    continue
                for sect in ("download", "savefile"):
                    add((prefs.get(sect) or {}).get("default_directory"))
        for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            if os.environ.get(env):
                add(os.path.join(os.environ[env], "Downloads"))
    for name in ("Downloads", "Transferências", "Descargas"):
        add(os.path.join(home, name))
    add(os.path.join(home, "Desktop"))
    return out


class Downloader:
    """Baixa a foto aberta: clica no botao Baixar marcado (ou Shift+D no Google
    Fotos), espera o arquivo aparecer na pasta de downloads (vigia varias pastas, caso
    o navegador salve em outra) e o move para o cache."""

    SKIP = (".crdownload", ".tmp", ".part", ".download", ".opdownload")

    def __init__(self, pg, folders, method, point, cache_dir, stop_flag):
        self.pg, self.method, self.point = pg, method, point
        self.folders = [folders] if isinstance(folders, str) else list(folders)
        self.cache, self.stop_flag = cache_dir, stop_flag
        self.found_folder = None

    def snapshot(self):
        snap = {}
        for fo in self.folders:
            try:
                snap[fo] = set(os.listdir(fo))
            except OSError:
                snap[fo] = set()
        return snap

    def trigger(self):
        try:
            if self.method == METHODS[1] or not self.point:
                self.pg.hotkey("shift", "d")
            else:
                self.pg.click(self.point[0], self.point[1])
        except Exception as e:
            fs = getattr(self.pg, "FailSafeException", None)
            if fs and isinstance(e, fs):
                raise StopScan("Interrompido (mouse no canto da tela).")
            raise

    def wait_new(self, before, timeout=12.0):
        t0, sizes = time.time(), {}
        while time.time() - t0 < timeout and not self.stop_flag.is_set():
            for i, fo in enumerate(self.folders):
                try:
                    names = os.listdir(fo)
                except OSError:
                    continue
                for f in names:
                    if f in before.get(fo, ()) or f.lower().endswith(self.SKIP):
                        continue
                    if i > 0 and os.path.splitext(f)[1].lower() not in EXTS:
                        continue   # nas pastas "extras" so aceita imagens
                    p = os.path.join(fo, f)
                    try:
                        sz = os.path.getsize(p)
                    except OSError:
                        continue
                    if sz > 0 and sizes.get(p) == sz:
                        self.found_folder = fo
                        return p
                    sizes[p] = sz
            time.sleep(0.15)
        return None

    def stash(self, path):
        os.makedirs(self.cache, exist_ok=True)
        base = os.path.basename(path)
        dest, k = os.path.join(self.cache, base), 1
        stem, ext = os.path.splitext(base)
        while os.path.exists(dest):
            dest = os.path.join(self.cache, f"{stem}~{k}{ext}")
            k += 1
        for attempt in range(10):   # o navegador pode demorar a soltar o arquivo
            try:
                shutil.move(path, dest)
                return dest
            except PermissionError:
                time.sleep(0.3)
        shutil.move(path, dest)
        return dest

    def fetch(self):
        """Baixa a foto atual. Devolve o caminho no cache ou None se nao baixou."""
        before = self.snapshot()
        self.trigger()
        p = self.wait_new(before)
        if not p:
            return None
        if self.found_folder in self.folders:   # lembra a pasta certa para as proximas
            self.folders.remove(self.found_folder)
            self.folders.insert(0, self.found_folder)
        return self.stash(p)


def sharpness(img):
    """Nitidez (variancia do laplaciano): sobe quando a foto termina de carregar."""
    w = min(640, img.width)
    g = np.asarray(img.convert("L").resize((w, max(1, int(img.height * w / img.width)))),
                   dtype=np.float32)
    if cv2 is not None:
        return float(cv2.Laplacian(g, cv2.CV_32F).var())
    return float(np.abs(np.diff(g, axis=1)).mean() ** 2)


def frame_sigs(img):
    """Assinaturas 48x48 (mesma foto?) e 24x24 (qual foto e esta?) de uma captura."""
    g = img.convert("L")
    return (np.asarray(g.resize((48, 48), Image.BOX), dtype=np.int16),
            np.asarray(g.resize((24, 24), Image.BOX), dtype=np.int16))


def grab_sig(region):
    """Assinatura (24x24, media de areas) da regiao da tela: muda quando a foto troca."""
    g = ImageGrab.grab(bbox=region).convert("L").resize((24, 24), Image.BOX)
    return np.asarray(g, dtype=np.int16)


# ----------------------------------------------------------------------------
# Componentes de interface
# ----------------------------------------------------------------------------
class ScrollFrame(ttk.Frame):
    """Painel com rolagem vertical: o conteudo vai em .inner."""

    def __init__(self, master, width=None):
        super().__init__(master)
        kw = {"width": width} if width else {}
        self.canvas = tk.Canvas(self, highlightthickness=0, **kw)
        self.vs = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vs.set)
        self.vs.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas)
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))


class StatusLog:
    """Caixa de mensagens com barra de rolagem (as mais novas embaixo). Funciona como a
    antiga linha de status: set(texto) / get()."""

    EPHEMERAL = ("Analisando ", "Lendo a foto", "Baixando a foto", "Capturando em")

    def __init__(self, max_lines=500):
        self.text, self.last, self.buffer, self.max = None, "", [], max_lines
        self._ephemeral = False

    def attach(self, text):
        self.text = text
        pend, self.buffer = self.buffer, []
        for line, eph in pend:
            self._add(line, eph)

    def set(self, msg):
        msg = str(msg)
        self.last = msg
        eph = msg.startswith(self.EPHEMERAL)
        line = f"{datetime.now():%H:%M:%S}  {msg}"
        if self.text is None:
            self.buffer.append((line, eph))
        else:
            self._add(line, eph)

    def get(self):
        return self.last

    def _add(self, line, eph):
        t = self.text
        t.configure(state="normal")
        if self._ephemeral:          # mensagens de andamento substituem a anterior (nao enchem a caixa)
            t.delete("end-2l", "end-1c")
        t.insert("end", line + "\n")
        self._ephemeral = eph
        try:   # limita o tamanho da caixa; um erro aqui nunca pode derrubar o programa
            n = int(str(t.index("end-1c")).split(".")[0])
            if n > self.max:
                t.delete("1.0", f"{n - self.max}.0")
        except Exception:
            pass
        t.configure(state="disabled")
        t.see("end")


# ----------------------------------------------------------------------------
# Interface
# ----------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Localizador de Placas")
        self.fit_window()
        self.scroll_canvases = []

        self.results = []
        self.seen = set()
        self.known_hashes = set()
        self.q = queue.Queue()
        self.stop_flag = threading.Event()
        self.ocr = None
        self.detector = None
        self.date_ocr = None
        self.warned = set()
        self.infer_lock = threading.Lock()
        self.scanning = False
        self.manual_busy = False
        self.pg = None
        self.ctx = None            # ultima foto identificada (para agrupar por semelhanca)
        self.region_photo = None
        self.region_date = None
        self.dl_point = None
        self.next_pt = None
        self.prev_pt = None
        self.sharp_hist = []   # nitidez das ultimas fotos (referencia do que e "nitida")
        self.cache_dir = os.path.join(tempfile.gettempdir(), "LocalizadorPlacas_fotos")
        self.cfg_path = os.path.join(data_dir(), "configuracao.json")
        self.hist_path = os.path.join(data_dir(), "historico.jsonl")   # copia local (caixa de saida)
        self.sync_lock = threading.Lock()
        self.run = None            # registro da busca em andamento (vai para o historico)
        self.run_id = None
        self.stats = {"fotos": 0}
        self.hotkey_cfg = "num0"
        self.hotkey_active = True
        self._dirty = False
        self._last_refresh = 0.0

        self.src = tk.StringVar(value="folder")
        self.folder_var = tk.StringVar()
        self.sub_var = tk.BooleanVar(value=True)
        self.limit_var = tk.StringVar()
        self.settle_var = tk.DoubleVar(value=1.5)
        self.tol_var = tk.IntVar(value=1)
        self.prec_var = tk.StringVar(value="Normal")
        self.sim_var = tk.StringVar(value="Flexível")
        self.window_var = tk.IntVar(value=3)
        self.endsame_var = tk.IntVar(value=5)
        self.method_var = tk.StringVar(value=METHODS[0])
        self.dir_var = tk.StringVar(value=DIRS[0])
        self.dlfolder_var = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "Downloads"))
        self.date_var = tk.StringVar(value="não selecionada (recomendado)")
        self.photo_var = tk.StringVar(value="não selecionada (obrigatório)")
        self.arrows_var = tk.StringVar(value="não marcadas (usa o teclado)")
        self.dl_var = tk.StringVar(value="não marcado")
        self.hotkey_var = tk.BooleanVar(value=True)
        self.hotkey_key = tk.StringVar(value="num0")
        self.hotkey_key.trace_add("write", lambda *a: setattr(
            self, "hotkey_cfg", self.hotkey_key.get().strip().lower()))
        self.hotkey_var.trace_add("write", lambda *a: setattr(
            self, "hotkey_active", bool(self.hotkey_var.get())))
        self.dest_var = tk.StringVar()
        self.report_var = tk.BooleanVar(value=True)
        self.shared_var = tk.StringVar(value=os.path.join(data_dir(), SHARED_NAME))
        self.shared_status = tk.StringVar(value="")
        self.status = StatusLog()

        self.build_ui()
        self.status.set("Pronto.")
        self.load_config()
        if sys.version_info >= (3, 13):
            self.status.set(f"Aviso: Python {sys.version.split()[0]}. O programa foi preparado para o Python 3.12 — "
                            "abra por abrir_localizador.bat.")
        self.on_src_change()
        self.start_hotkey()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(150, self.poll)
        self.after(800, self.sync_now)

    # ---------------------------------------------------------------- layout
    def fit_window(self):
        """Janela do tamanho da tela de trabalho (nada fica cortado). No Windows abre maximizada."""
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = max(640, sw - 20), max(480, sh - 90)
        self.geometry(f"{w}x{h}+10+10")
        self.minsize(min(900, w), min(520, h))
        if sys.platform.startswith("win"):
            try:
                self.state("zoomed")
            except Exception:
                pass

    def guard(self, w):
        """A roda do mouse sobre caixas e numeros rola o painel, em vez de mudar o valor."""
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            w.bind(ev, lambda e: (self.on_wheel(e), "break")[1])
        return w

    def on_wheel(self, e):
        """Roda do mouse: rola o painel que esta sob o ponteiro (configuracoes ou lista)."""
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return
        while w is not None:
            if isinstance(w, (tk.Text, ttk.Treeview)):
                return   # essas caixas rolam sozinhas
            if w in self.scroll_canvases:
                d = -1 if (getattr(e, "delta", 0) > 0 or getattr(e, "num", 0) == 4) else 1
                w.yview_scroll(d * 2, "units")
                return
            w = getattr(w, "master", None)

    def wheel(self, e):
        self.on_wheel(e)

    def build_ui(self):
        """Duas colunas: configuracoes (com rolagem) a esquerda e resultados a direita,
        mais a caixa de mensagens embaixo. Os botoes principais ficam sempre visiveis."""
        scale = 1.0
        try:
            scale = max(1.0, self.winfo_fpixels("1i") / 96.0)
        except Exception:
            pass
        lw = int(min(max(self.winfo_screenwidth() * 0.34, 470 * scale), 640 * scale))
        wrap = max(260, lw - int(70 * scale))
        self.scroll_canvases = []
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        # ---------------- coluna esquerda: botoes fixos + configuracoes com rolagem
        leftcol = ttk.Frame(self)
        leftcol.grid(row=0, column=0, sticky="ns", padx=(8, 4), pady=(6, 0))
        ctrl = ttk.Frame(leftcol)
        ctrl.pack(fill="x", pady=(0, 4))
        r1 = ttk.Frame(ctrl)
        r1.pack(fill="x")
        self.start_btn = ttk.Button(r1, text="▶ Iniciar busca", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(r1, text="■ Parar", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        ttk.Button(r1, text="Limpar lista", command=self.clear).pack(side="left")
        ttk.Button(r1, text="Excluir desmarcadas", command=self.remove_unchecked).pack(side="left", padx=6)
        r2 = ttk.Frame(ctrl)
        r2.pack(fill="x", pady=(4, 0))
        ttk.Button(r2, text="➕ Adicionar foto atual", command=self.add_current).pack(side="left")
        ttk.Label(r2, text="atalho:").pack(side="left", padx=(8, 0))
        ttk.Entry(r2, textvariable=self.hotkey_key, width=6).pack(side="left", padx=2)
        ttk.Checkbutton(r2, text="ativo", variable=self.hotkey_var).pack(side="left")
        ttk.Button(r2, text="📋 Histórico", command=self.show_history).pack(side="left", padx=(8, 0))
        self.progress = ttk.Progressbar(ctrl, mode="determinate")
        self.progress.pack(fill="x", pady=(6, 0))

        left = ScrollFrame(leftcol, width=lw)
        left.pack(fill="both", expand=True)
        self.scroll_canvases.append(left.canvas)
        L = left.inner

        # ---- 1. fonte das imagens
        f1 = ttk.LabelFrame(L, text="1. Fonte das imagens")
        f1.pack(fill="x", padx=2, pady=(0, 6))
        f1.columnconfigure(1, weight=1)
        ttk.Radiobutton(f1, text="Pasta (Google Drive para computador ou local)",
                        variable=self.src, value="folder",
                        command=self.on_src_change).grid(row=0, column=0, columnspan=3, sticky="w", padx=6)
        self.folder_entry = ttk.Entry(f1, textvariable=self.folder_var)
        self.folder_entry.grid(row=1, column=0, columnspan=2, sticky="ew", padx=6, pady=3)
        self.folder_btn = ttk.Button(f1, text="Escolher...", command=self.pick_folder)
        self.folder_btn.grid(row=1, column=2, padx=(0, 6))
        self.sub_chk = ttk.Checkbutton(f1, text="Incluir subpastas", variable=self.sub_var)
        self.sub_chk.grid(row=2, column=0, columnspan=3, sticky="w", padx=6)
        ttk.Separator(f1, orient="horizontal").grid(row=3, column=0, columnspan=3, sticky="ew", padx=6, pady=6)
        ttk.Radiobutton(f1, text="Tela: foto aberta no Drive (lê na tela e só baixa as que batem)",
                        variable=self.src, value="screen",
                        command=self.on_src_change).grid(row=4, column=0, columnspan=3, sticky="w", padx=6)

        def mark_row(r, text, kind, var, attr):
            b = ttk.Button(f1, text=text, command=lambda: self.pick_region(kind))
            b.grid(row=r, column=0, sticky="w", padx=6, pady=2)
            ttk.Label(f1, textvariable=var, wraplength=wrap).grid(row=r, column=1, columnspan=2,
                                                                  sticky="w", padx=(0, 6))
            setattr(self, attr, b)

        mark_row(5, "Marcar área da data...", "date", self.date_var, "date_btn")
        mark_row(6, "Marcar área da foto...", "photo", self.photo_var, "photo_btn")
        mark_row(7, "Marcar botão Baixar...", "dl", self.dl_var, "dl_btn")
        self.method_cb = self.guard(ttk.Combobox(f1, textvariable=self.method_var, values=METHODS,
                                                 state="readonly"))
        self.method_cb.grid(row=8, column=0, columnspan=3, sticky="ew", padx=6, pady=2)
        mark_row(9, "Marcar setas › ‹ (opcional)...", "arrows", self.arrows_var, "arrows_btn")
        ttk.Label(f1, text="Pasta de downloads do navegador:").grid(row=10, column=0, columnspan=3,
                                                                    sticky="w", padx=6, pady=(4, 0))
        self.dlfolder_entry = ttk.Entry(f1, textvariable=self.dlfolder_var)
        self.dlfolder_entry.grid(row=11, column=0, columnspan=2, sticky="ew", padx=6, pady=2)
        self.dlfolder_btn = ttk.Button(f1, text="Escolher...", command=self.pick_dlfolder)
        self.dlfolder_btn.grid(row=11, column=2, padx=(0, 6))
        ttk.Label(f1, text="Espera pela nitidez da foto (s):").grid(row=12, column=0, columnspan=2,
                                                                    sticky="w", padx=6, pady=(4, 0))
        self.spin = self.guard(ttk.Spinbox(f1, from_=0.5, to=15, increment=0.5, width=5,
                                           textvariable=self.settle_var))
        self.spin.grid(row=12, column=2, padx=(0, 6), pady=(4, 0))
        ttk.Label(f1, text="Direção:").grid(row=13, column=0, sticky="w", padx=6, pady=2)
        self.dir_cb = self.guard(ttk.Combobox(f1, textvariable=self.dir_var, values=DIRS, state="readonly"))
        self.dir_cb.grid(row=13, column=1, columnspan=2, sticky="ew", padx=(0, 6), pady=2)
        self.test_btn = ttk.Button(f1, text="Testar (leitura na tela + download)", command=self.test_once)
        self.test_btn.grid(row=14, column=0, columnspan=3, sticky="w", padx=6, pady=4)
        ttk.Label(f1, foreground="#555555", wraplength=wrap, justify="left",
                  text="Como usar: abra a primeira foto no visualizador do Drive; marque a área da foto, a da data "
                       "e o botão Baixar (ou use Shift+D no Google Fotos). Se as fotos não passarem sozinhas, marque "
                       "as setas. Ao iniciar você tem 5 s para clicar na foto do Drive. Para ir da mais antiga para a "
                       "mais recente, abra a mais antiga e escolha a direção ←."
                  ).grid(row=15, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 4))
        ttk.Separator(f1, orient="horizontal").grid(row=16, column=0, columnspan=3, sticky="ew", padx=6, pady=4)
        ttk.Label(f1, text="Data limite (opcional, dd/mm/aaaa):").grid(row=17, column=0, columnspan=2,
                                                                       sticky="w", padx=6)
        ttk.Entry(f1, textvariable=self.limit_var, width=14).grid(row=17, column=2, padx=(0, 6))
        ttk.Label(f1, foreground="#555555", wraplength=wrap, justify="left",
                  text="Pasta: só entram fotos dessa data em diante. Tela: para ao passar dela (da mais recente para "
                       "a antiga, ao ficar mais antiga; com ←, ao ficar mais nova)."
                  ).grid(row=18, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 4))

        # ---- 2. placas solicitadas e opcoes
        f2 = ttk.LabelFrame(L, text="2. Placas solicitadas (obrigatório)")
        f2.pack(fill="x", padx=2, pady=(0, 6))
        ttk.Label(f2, foreground="#555555", wraplength=wrap, justify="left",
                  text="Uma por linha ou separadas por vírgula. Só estas serão listadas."
                  ).pack(anchor="w", padx=6, pady=(2, 0))
        tf = ttk.Frame(f2)
        tf.pack(fill="x", padx=6, pady=4)
        self.txt = tk.Text(tf, height=6, width=26, font=("Consolas", 11))
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="x", expand=True)
        sb.pack(side="left", fill="y")
        opt = ttk.Frame(f2)
        opt.pack(fill="x", padx=6, pady=(0, 6))
        opt.columnconfigure(0, weight=1)

        def opt_row(r, label, widget):
            ttk.Label(opt, text=label, wraplength=wrap - 90, justify="left").grid(row=r, column=0, sticky="w", pady=2)
            widget.grid(row=r, column=1, sticky="e", padx=(6, 0), pady=2)

        opt_row(0, "Tolerância a erros de leitura:",
                self.guard(ttk.Spinbox(opt, from_=0, to=2, width=5, textvariable=self.tol_var)))
        opt_row(1, "Precisão (Rápida acha menos; Máxima acha placas de ângulos difíceis):",
                self.guard(ttk.Combobox(opt, textvariable=self.prec_var, values=list(PRECISION),
                                        state="readonly", width=9)))
        opt_row(2, "Agrupar fotos seguidas parecidas:",
                self.guard(ttk.Combobox(opt, textvariable=self.sim_var, values=list(SIM_LEVELS),
                                        state="readonly", width=9)))
        opt_row(3, "Painel/carroceria: incluir até N fotos seguintes do mesmo dia (0 = desligado):",
                self.guard(ttk.Spinbox(opt, from_=0, to=10, width=5, textvariable=self.window_var)))
        opt_row(4, "Parar após N fotos iguais seguidas:",
                self.guard(ttk.Spinbox(opt, from_=2, to=50, width=5, textvariable=self.endsame_var)))

        # ---------------- coluna direita: resultados, salvar, documento compartilhado
        right = ttk.Frame(self)
        right.grid(row=0, column=1, sticky="nsew", padx=(4, 8), pady=(6, 0))

        f6 = ttk.LabelFrame(right, text="5. Documento compartilhado (histórico e placas pendentes) — "
                                        "use o MESMO arquivo em todas as versões do programa")
        f6.pack(side="bottom", fill="x", pady=(6, 0))
        r6 = ttk.Frame(f6)
        r6.pack(fill="x")
        ttk.Entry(r6, textvariable=self.shared_var).pack(side="left", fill="x", expand=True, padx=6, pady=(6, 2))
        ttk.Button(r6, text="Escolher/criar arquivo...", command=self.pick_shared).pack(side="left", padx=4)
        ttk.Button(r6, text="Sincronizar agora", command=self.sync_now).pack(side="left", padx=(0, 6))
        ttk.Label(f6, textvariable=self.shared_status, foreground="#555555", wraplength=900,
                  justify="left").pack(anchor="w", padx=6, pady=(0, 4))

        f5 = ttk.LabelFrame(right, text="4. Salvar fotos marcadas")
        f5.pack(side="bottom", fill="x", pady=(6, 0))
        ttk.Entry(f5, textvariable=self.dest_var).pack(side="left", fill="x", expand=True, padx=6, pady=6)
        ttk.Button(f5, text="Escolher pasta de destino...", command=self.pick_dest).pack(side="left", padx=4)
        ttk.Button(f5, text="💾 Salvar fotos", command=self.save_all).pack(side="left", padx=6)
        ttk.Checkbutton(f5, text="gerar relatório (.txt)", variable=self.report_var).pack(side="left", padx=(0, 6))

        f4 = ttk.LabelFrame(right, text="3. Resultados (agrupados por placa, ordenados por data)")
        f4.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(f4, highlightthickness=0)
        vs = ttk.Scrollbar(f4, orient="vertical", command=self.canvas.yview)
        hs = ttk.Scrollbar(f4, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        vs.pack(side="right", fill="y")
        hs.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas)
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.sync_scroll())
        self.scroll_canvases.append(self.canvas)

        # ---------------- mensagens (com barra de rolagem)
        logf = ttk.LabelFrame(self, text="Mensagens")
        logf.grid(row=1, column=0, columnspan=2, sticky="ew", padx=8, pady=6)
        logt = tk.Text(logf, height=4, wrap="word", state="disabled", font=("Segoe UI", 9))
        logs = ttk.Scrollbar(logf, orient="vertical", command=logt.yview)
        logt.configure(yscrollcommand=logs.set)
        logs.pack(side="right", fill="y")
        logt.pack(side="left", fill="both", expand=True)
        self.status.attach(logt)

        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(ev, self.on_wheel)

    # --------------------------------------------------------------- rolagem
    def sync_scroll(self):
        self.inner.update_idletasks()
        self.canvas.itemconfig(self.win, width=max(self.canvas.winfo_width(),
                                                   self.inner.winfo_reqwidth()))
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    # ---------------------------------------------------------------- acoes
    def on_src_change(self):
        folder = self.src.get() == "folder"
        for w in (self.folder_entry, self.folder_btn, self.sub_chk):
            w.configure(state="normal" if folder else "disabled")
        for w in (self.date_btn, self.photo_btn, self.dl_btn, self.arrows_btn, self.dlfolder_entry,
                  self.dlfolder_btn, self.spin, self.test_btn):
            w.configure(state="disabled" if folder else "normal")
        self.method_cb.configure(state="disabled" if folder else "readonly")
        self.dir_cb.configure(state="disabled" if folder else "readonly")

    def pick_folder(self):
        d = filedialog.askdirectory(title="Pasta com as fotos (ex.: Google Drive)")
        if d:
            self.folder_var.set(d)

    def pick_dest(self):
        d = filedialog.askdirectory(title="Pasta onde salvar as fotos")
        if d:
            self.dest_var.set(d)

    def pick_dlfolder(self):
        d = filedialog.askdirectory(title="Pasta onde o navegador salva os downloads")
        if d:
            self.dlfolder_var.set(d)

    def pick_region(self, kind):
        """Arraste na tela para marcar a area da data / da foto; ou clique no botao Baixar."""
        self.withdraw()
        self.update()
        time.sleep(0.3)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        top = tk.Toplevel(self)
        top.overrideredirect(True)
        top.geometry(f"{sw}x{sh}+0+0")
        top.attributes("-topmost", True)
        top.attributes("-alpha", 0.3)
        cv = tk.Canvas(top, bg="black", highlightthickness=0, cursor="crosshair")
        cv.pack(fill="both", expand=True)
        what = {"photo": "Arraste para marcar a área da FOTO",
                "date": "Arraste para marcar só o texto da DATA",
                "dl": "CLIQUE em cima do botão BAIXAR do visualizador",
                "arrows": "CLIQUE na seta PRÓXIMA  ›  do visualizador"}[kind]
        label_id = cv.create_text(sw // 2, 50, fill="white", font=("Segoe UI", 18),
                                  text=f"{what}  (botão direito ou Esc cancela)")
        st, pts = {}, []

        def finish_arrows():
            top.destroy()
            self.deiconify()
            if pts:
                self.next_pt = pts[0]
                self.prev_pt = pts[1] if len(pts) > 1 else None
                self.arrows_var.set("marcadas: › " + str(pts[0]) + (f"  ‹ {pts[1]}" if len(pts) > 1 else "  (‹ usa o teclado)"))

        def finish(box):
            top.destroy()
            self.deiconify()
            if not box:
                return
            if kind == "arrows":
                return
            if kind == "dl":
                self.dl_point = (box[0], box[1])
                self.dl_var.set(f"marcado em ({box[0]}, {box[1]}) — não mova a janela do navegador")
                return
            x1, y1, x2, y2 = box
            x1, x2 = sorted((x1, x2))
            y1, y2 = sorted((y1, y2))
            w, h = x2 - x1, y2 - y1
            ok = (w > 40 and h > 40) if kind == "photo" else (w > 20 and h > 8)
            if not ok:
                return
            txt = f"{w}×{h} px em ({x1}, {y1})"
            if kind == "photo":
                self.region_photo = (x1, y1, x2, y2)
                self.photo_var.set(txt)
            else:
                self.region_date = (x1, y1, x2, y2)
                self.date_var.set(txt)

        def press(e):
            if kind == "dl":
                finish((e.x_root, e.y_root))
                return
            if kind == "arrows":
                pts.append((e.x_root, e.y_root))
                if len(pts) == 1:
                    cv.itemconfigure(label_id, text="Agora CLIQUE na seta ANTERIOR  ‹  (botão direito pula)")
                else:
                    finish_arrows()
                return
            st["c0"] = (e.x, e.y)
            st["r0"] = (e.x_root, e.y_root)
            st["id"] = cv.create_rectangle(e.x, e.y, e.x, e.y, outline="red", width=3)

        def drag(e):
            if "id" in st:
                cv.coords(st["id"], *st["c0"], e.x, e.y)

        def release(e):
            if kind != "dl":
                finish((*st["r0"], e.x_root, e.y_root) if "r0" in st else None)

        cv.bind("<ButtonPress-1>", press)
        cv.bind("<B1-Motion>", drag)
        cv.bind("<ButtonRelease-1>", release)
        cv.bind("<Button-3>", lambda e: finish_arrows() if (kind == "arrows" and pts) else finish(None))
        top.bind("<Escape>", lambda e: finish(None))
        top.focus_force()

    def set_running(self, run):
        self.start_btn.configure(state="disabled" if run else "normal")
        self.stop_btn.configure(state="normal" if run else "disabled")

    def requested(self):
        return parse_plates(self.txt.get("1.0", "end"))

    def read_opts(self):
        try:
            tol = max(0, min(3, int(self.tol_var.get())))
        except Exception:
            tol = 1
        return tol, self.prec_var.get(), self.sim_var.get()

    def read_inputs(self):
        """Valida placas e data limite. Devolve (placas, limite) ou None."""
        req = self.requested()
        if not req:
            messagebox.showwarning("Placas", "Informe ao menos uma placa solicitada.\n"
                                             "Só as placas informadas serão listadas.")
            return None
        try:
            limit = parse_limit(self.limit_var.get())
        except ValueError:
            messagebox.showwarning("Data limite", "Use o formato dd/mm/aaaa (ex.: 15/09/2026) "
                                                  "ou deixe em branco.")
            return None
        return req, limit

    @staticmethod
    def _int(var, default, lo, hi):
        try:
            return max(lo, min(hi, int(var.get())))
        except Exception:
            return default

    def snapshot_cfg(self, req, limit):
        """Configuracao lida na thread principal para as threads de trabalho."""
        tol, prec, sim = self.read_opts()
        try:
            settle = max(0.5, float(self.settle_var.get()))
        except Exception:
            settle = 1.5
        return {"req": req, "limit": limit, "tol": tol, "precision": prec, "sim": sim,
                "settle": settle, "rd": self.region_date, "rp": self.region_photo,
                "next_pt": self.next_pt, "prev_pt": self.prev_pt,
                "reverse": self.dir_var.get() == DIRS[1],
                "window": self._int(self.window_var, 3, 0, 10),
                "end_same": self._int(self.endsame_var, END_SAME, 2, 50),
                "method": self.method_var.get(), "point": self.dl_point,
                "dlfolder": self.dlfolder_var.get().strip()}

    def need_screen_setup(self):
        if not self.region_photo:
            messagebox.showwarning("Área da foto", "Clique em \"Marcar área da foto...\" e arraste sobre a "
                                                   "foto aberta no Drive (o programa lê a placa ali).")
            return False
        if self.method_var.get() == METHODS[0] and not self.dl_point:
            messagebox.showwarning("Botão Baixar", "Clique em \"Marcar botão Baixar...\" e clique em cima do "
                                                   "botão Baixar do visualizador (ou escolha o método "
                                                   "\"Atalho Shift+D\" no Google Fotos).")
            return False
        if not os.path.isdir(self.dlfolder_var.get().strip()):
            messagebox.showwarning("Downloads", "Escolha a pasta onde o navegador salva os downloads.")
            return False
        return True

    def start(self):
        if self.scanning:
            return
        inp = self.read_inputs()
        if not inp:
            return
        req, limit = inp
        if self.src.get() == "folder":
            folder = self.folder_var.get().strip()
            if not os.path.isdir(folder):
                messagebox.showwarning("Pasta", "Escolha uma pasta válida com as fotos.")
                return
            target, args = self.scan_folder, (folder, self.sub_var.get(), self.snapshot_cfg(req, limit))
        else:
            if not self.need_screen_setup():
                return
            target, args = self.scan_screen, (self.snapshot_cfg(req, limit),)
        self.begin_run(req, limit)
        self.stop_flag.clear()
        self.scanning = True
        self.set_running(True)
        threading.Thread(target=target, args=args, daemon=True).start()

    def stop(self):
        self.stop_flag.set()
        self.status.set("Parando...")

    # ---------------------------------------------------------- lista / grupos
    def safe_remove(self, path):
        try:
            os.remove(path)
        except OSError:
            pass

    def drop_file_if_unused(self, path):
        """Apaga do cache a foto baixada que saiu da lista (nunca mexe em arquivos do usuario)."""
        if path and os.path.abspath(path).startswith(os.path.abspath(self.cache_dir)) \
                and not any(r["path"] == path for r in self.results):
            self.safe_remove(path)

    def clear(self):
        paths = {r["path"] for r in self.results}
        self.results.clear()
        self.seen.clear()
        self.known_hashes.clear()
        self.ctx = None
        for p in paths:
            self.drop_file_if_unused(p)
        self.progress["value"] = 0
        self.refresh_list()
        self.status.set("Lista limpa.")

    def move_to_group(self, r, new):
        """Move a foto para outro grupo (existente ou novo, digitando o nome/placa)."""
        new, old = norm_group(new), r["plate"]
        if not new or new == old:
            return
        if r["name_var"].get().strip() in ("", old):   # nome ainda era o padrao
            r["name_var"].set(new)
        r["plate"] = new
        self.refresh_list()

    def remove_result(self, r):
        if r in self.results:
            self.results.remove(r)
            self.drop_file_if_unused(r["path"])
        self.refresh_list()

    def remove_unchecked(self):
        gone = [r for r in self.results if not r["sel_var"].get()]
        if not gone:
            messagebox.showinfo("Excluir", "Nenhuma foto desmarcada na lista.")
            return
        if messagebox.askyesno("Excluir", f"Excluir {len(gone)} foto(s) desmarcada(s) da lista?\n"
                                          "(arquivos originais da sua pasta não são apagados)"):
            self.results = [r for r in self.results if r["sel_var"].get()]
            for r in gone:
                self.drop_file_if_unused(r["path"])
            self.refresh_list()

    # ----------------------------------------------------------------- motores
    def get_ocr(self):
        if self.ocr is None:
            self.q.put(("status", "Carregando OCR..."))
            self.ocr = OCREngine()
        if self.ocr.kind is None:
            raise FatalError(ocr_missing_msg(self.ocr.errors))
        return self.ocr

    def get_date_ocr(self):
        """OCR proprio para as datas (nao disputa com a leitura das placas)."""
        if self.date_ocr is None:
            self.date_ocr = OCREngine()
        if self.date_ocr.kind is None:
            raise FatalError(ocr_missing_msg(self.date_ocr.errors))
        return self.date_ocr

    def get_detector(self):
        if self.detector is None:
            self.q.put(("status", "Carregando leitor de placas (na 1ª vez baixa os modelos; "
                                  "precisa de internet)..."))
            self.detector = PlateDetector()
            if self.detector.ok:
                self.q.put(("status", "Leitor de placas carregado: " + self.detector.info))
            else:
                self.q.put(("warn",
                            "O leitor de placas dedicado não está disponível; vou usar só o OCR "
                            "geral (bem menos preciso para placas).\n\nPara ativar, instale:\n"
                            f'    "{sys.executable}" -m pip install "fast-alpr[onnx]"\n\n'
                            f"Detalhe: {self.detector.error}"))
        return self.detector if self.detector.ok else None

    def ensure_engines(self):
        det = self.get_detector()
        try:
            self.get_ocr()
        except FatalError:
            if not det:
                raise

    def get_pg(self):
        if self.pg is None:
            try:
                import pyautogui as pg
            except Exception:
                raise FatalError("Para apertar a seta e baixar a foto, instale:\n"
                                 f'    "{sys.executable}" -m pip install pyautogui')
            pg.FAILSAFE = True
            pg.PAUSE = 0.05
            self.pg = pg
        return self.pg

    # ------------------------------------------------ leitura das placas (foto)
    def analyze(self, img, req, tol, precision):
        """Procura as placas solicitadas na foto, por etapas (para na primeira que
        achar leitura exata): 1) detector + leitor de placas; 2) tambem em versoes
        realcadas, giradas e em pedacos da foto; 3) mais variantes (so Maxima);
        4) OCR geral. Devolve (acertos, textos_de_placas_lidos)."""
        det = self.get_detector()
        ocr = None
        try:
            ocr = self.get_ocr()
        except FatalError:
            if not det:
                raise
        bgr = to_bgr(img)
        cands, det_texts, boxes, done = [], [], [], set()
        extra = {"gen_texts": []}
        for st in PRECISION.get(precision, PRECISION["Normal"]):
            if st == "general":
                if ocr:
                    gen = self.general_cands(img, bgr, boxes, ocr, precision)
                    extra["gen_texts"] = [g[0] for g in gen]
                    cands += gen
            elif det:
                boxes = merge_boxes(boxes + det.detect_stage(bgr, st))
                for box in boxes:
                    crop = padded_crop(bgr, box)
                    if crop is None:
                        continue
                    cx, cy, h = box_center(box)
                    here = []
                    try:   # placa sobre o amarelo = placa do guincho: nao conta como "outro carro"
                        truck = cv2 is not None and ring_yellow(bgr, box) >= 0.20
                    except Exception:
                        truck = False
                    for vname in VARIANTS[st]:
                        if (box, vname) in done:
                            continue
                        done.add((box, vname))
                        try:
                            v = make_variant(crop, vname)
                        except Exception:
                            continue
                        for t in det.read(v):
                            here.append((t, cx, cy, h))
                            if not truck:
                                det_texts.append(t)
                        if find_requested(here, req, 0.0):   # leitura exata: basta
                            break
                    cands += here
            hits = find_requested(cands, req, tol)
            if any(x[5] == 0 for x in hits):
                return hits, det_texts, extra
        return find_requested(cands, req, tol), det_texts, extra

    def general_cands(self, img, bgr, boxes, ocr, precision):
        small = shrink(img, GENERAL_SIDE)
        k = img.width / small.width
        its = ocr.items(small)
        if precision == "Máxima" and cv2 is not None:
            its += ocr.items(to_pil(enhance_one(to_bgr(small), "flatclahe")))
        out = [(t, cx * k, cy * k, h * k) for t, cx, cy, h in its]
        for box in boxes[:3]:      # OCR geral tambem nos recortes das placas
            crop = padded_crop(bgr, box)
            if crop is None:
                continue
            cx, cy, h = box_center(box)
            vs = [crop] + ([enhance_one(crop, "flat")] if cv2 is not None else [])
            for v in vs:
                out += [(t, cx, cy, h) for t, _x, _y, _h in ocr.items(to_pil(upscale(v)))]
        return out

    @staticmethod
    def is_dashboard(texts):
        """Foto de painel: o OCR leu km/h, rpm ou x1000 nos mostradores."""
        return any(re.search(r"KM\s*/?\s*H|RPM|X\s*1000", str(t).upper()) for t in texts)

    def match_ctx(self, sig, dt, det_texts, gen_texts, cfg, level, dry=False):
        """Esta foto (sem placa solicitada) pertence ao carro da ultima foto identificada?
        - ate `window` fotos seguintes, no mesmo dia: entra (painel, carroceria, o que
          vier), a menos que mostre a placa de OUTRO carro;
        - depois da janela: so se for visualmente parecida (mesmo carro, cena igual).
        Na duvida, entra (voce exclui o que nao for). Devolve (entra?, texto)."""
        ctx = self.ctx
        if ctx is None:
            return False, ""
        since = ctx["since"] + 1
        if not dry:
            ctx["since"] = since
        d = dt.date() if dt else None
        if ctx["date"] and d and ctx["date"] != d:
            return False, ""                       # outro dia: outro servico
        for t in det_texts:                        # leu a placa de OUTRO carro (nao a do guincho)
            n = norm(t)
            if len(n) >= 6 and approx_cost(ctx["group"], n)[0] >= 2.5:
                return False, ""
        visual = ""
        if sig and level:
            for ref in (ctx["last"], ctx["anchor"]):
                if ref is None or not size_close(ref["size"], sig["size"]):
                    continue
                try:
                    sc = scene_score(ref, sig)
                except Exception:
                    continue
                if sc["corr"] >= level[0] and sc["orb"] >= level[1]:        # mesmo angulo
                    visual = f"semelhante: {sc['orb']} pontos em comum, cor {sc['corr']:.2f}"
                elif sc["corr2"] >= level[0] and sc["sift"] >= level[2]:   # outro angulo, mesmo lugar
                    visual = f"mesmo carro, outro ângulo: {sc['sift']} pontos em comum"
                if visual:
                    break
        if visual:
            return True, visual
        if cfg.get("window", 0) and since <= cfg["window"]:
            if self.is_dashboard(gen_texts):
                return True, f"painel (foto {since} após a identificada)"
            return True, f"na sequência (foto {since} após a identificada)"
        return False, ""

    def decide(self, img, osize, dt, cfg, force=False, dry=False):
        """Destino de uma foto ja carregada: placas solicitadas lidas ou, se vier logo
        depois de uma foto identificada (mesmo dia), o mesmo grupo. force: sempre entra
        (grupo SEM PLACA); dry: so testa. Devolve {"entries": [...], "summary": texto}."""
        hits, det_texts, gen_texts = [], [], []
        if cfg["req"]:
            with self.infer_lock:
                res = self.analyze(img, cfg["req"], cfg["tol"], cfg["precision"])
            hits, det_texts = res[0], res[1]
            if len(res) > 2:
                gen_texts = res[2].get("gen_texts", [])
        level = SIM_LEVELS.get(cfg["sim"])
        sig = visual_signature(img, osize) if (level and cv2 is not None) else None
        entries = []

        def whole_thumb():
            t = img.copy()
            t.thumbnail((90, 70))
            return t

        d = dt.date() if dt else None
        if hits:
            summary = "placa solicitada: " + ", ".join(
                x[0] if x[5] == 0 else f"{x[0]} (lido {x[4]})" for x in hits)
            for plate, cx, cy, h, read, cost in hits:
                entries.append({"group": plate, "read": read, "cost": cost, "assoc": False,
                                "thumb": crop_thumb(img, cx, cy, h)})
            if not dry:
                best = min(hits, key=lambda x: x[5])
                self.ctx = {"group": best[0], "anchor": sig, "last": sig, "date": d, "since": 0}
        else:
            summary = "nenhuma placa solicitada"
            try:
                ok, info = self.match_ctx(sig, dt, det_texts, gen_texts, cfg, level, dry=dry)
            except Exception:
                ok, info = False, ""
            if ok:
                grp = self.ctx["group"]
                summary = f"agrupada em {grp}: {info}"
                entries.append({"group": grp, "read": f"≈ {info}", "cost": 0.0,
                                "assoc": True, "thumb": whole_thumb()})
                if not dry and sig:
                    self.ctx["last"] = sig
            else:
                if not dry:
                    self.ctx = None
                if force:
                    entries.append({"group": NO_PLATE, "read": "", "cost": 0.0, "assoc": False,
                                    "thumb": whole_thumb()})
                    summary += f" — adicionada em {NO_PLATE}"
        return {"entries": entries, "summary": summary}

    def add_hit(self, e, path, dt, date_only, origin, fhash, beep=False):
        self.q.put(("hit", {
            "plate": e["group"], "read": e["read"], "cost": e["cost"], "assoc": e["assoc"],
            "dt": dt, "date_only": date_only, "path": path, "data": None,
            "ext": os.path.splitext(path)[1].lower() or ".jpg", "origin": origin,
            "thumb": e["thumb"], "key": ("f", path, e["group"]), "hash": fhash, "beep": beep}))

    def process_photo(self, path, dt, date_only, cfg, own_file, force=False, fhash=None,
                      origin=None, dry=False, beep=False):
        """Le um ARQUIVO de foto (pasta ou foto baixada) e a coloca na lista. Devolve o resumo.
        own_file: foto baixada (apagada do cache se nao entrar na lista)."""
        if fhash and fhash in self.known_hashes and not dry:
            if own_file:
                self.safe_remove(path)
            return "foto repetida (já está na lista)"
        img, osize = load_photo(path)
        dec = self.decide(img, osize, dt, cfg, force=force, dry=dry)
        if not dry:
            for e in dec["entries"]:
                self.add_hit(e, path, dt, date_only, origin or os.path.basename(path), fhash, beep)
            if own_file and not dec["entries"]:
                self.safe_remove(path)
        return dec["summary"]

    # ------------------------------------------------------- busca na pasta
    def scan_folder(self, folder, sub, cfg):
        msg, alert = "Concluído.", None
        try:
            files = []
            if sub:
                for root, _, fs in os.walk(folder):
                    files += [os.path.join(root, f) for f in fs
                              if os.path.splitext(f)[1].lower() in EXTS]
            else:
                files = [os.path.join(folder, f) for f in os.listdir(folder)
                         if os.path.splitext(f)[1].lower() in EXTS]
            files.sort()
            total = len(files)
            if not total:
                msg = "Nenhuma imagem encontrada na pasta."
                return
            with self.infer_lock:
                self.ensure_engines()
            self.ctx = None
            fails, first_err = 0, ""
            for i, p in enumerate(files, 1):
                if self.stop_flag.is_set():
                    msg = "Parado."
                    break
                if fails >= 3:
                    msg, alert = "Erro.", ("A leitura das imagens falhou 3 vezes seguidas.\n\n"
                                           f"Último erro: {first_err}")
                    break
                self.stats["fotos"] = i
                self.q.put(("progress", i, total, os.path.basename(p)))
                try:
                    dt = photo_date(p)
                    if not (cfg["limit"] and dt.date() < cfg["limit"]):
                        self.process_photo(p, dt, False, cfg, own_file=False, fhash=file_hash(p))
                    fails = 0
                except FatalError:
                    raise
                except Exception as e:
                    fails += 1  # arquivo ilegivel: segue; 3 falhas seguidas = erro
                    first_err = str(e) or repr(e)
        except FatalError as e:
            msg, alert = "Busca interrompida.", str(e)
        except Exception as e:
            msg, alert = "Erro.", f"{type(e).__name__}: {e}"
        finally:
            self.q.put(("scan_done", msg, alert))

    # ------------------------------------- varredura da tela (foto aberta no Drive)
    def go(self, pg, cfg, direction):
        """Avanca (+1) ou volta (-1) NO SENTIDO DA VARREDURA. Na direcao ←, avancar e usar
        a seta esquerda (ou a seta anterior marcada). Clica na seta marcada ou usa o teclado."""
        phys = -direction if cfg.get("reverse") else direction
        pt = cfg["next_pt"] if phys > 0 else cfg["prev_pt"]
        try:
            if pt:
                pg.click(pt[0], pt[1])
            else:
                pg.press("right" if phys > 0 else "left")
        except Exception as e:
            fs = getattr(pg, "FailSafeException", None)
            if fs and isinstance(e, fs):
                raise StopScan("Interrompido (mouse no canto da tela).")
            raise

    def refocus(self, pg, cfg):
        """Depois de clicar em Baixar o teclado pode ficar no botao: um clique na foto
        devolve o foco ao visualizador para as setas do teclado voltarem a funcionar."""
        if cfg["next_pt"] and cfg["prev_pt"]:   # com as duas setas marcadas o teclado nao e usado
            return
        x1, y1, x2, y2 = cfg["rp"]
        try:
            pg.click((x1 + x2) // 2, (y1 + y2) // 2)
        except Exception as e:
            fs = getattr(pg, "FailSafeException", None)
            if fs and isinstance(e, fs):
                raise StopScan("Interrompido (mouse no canto da tela).")
            raise

    def wait_change(self, region, prev_sig, timeout):
        """Espera a foto da tela trocar (assinatura em baixa resolucao, que ignora o
        borrado -> nitido)."""
        t0 = time.time()
        while time.time() - t0 < timeout and not self.stop_flag.is_set():
            sig = grab_sig(region)
            if prev_sig is None or float(np.abs(sig - prev_sig).mean()) >= CHANGE_THR:
                time.sleep(0.12)   # deixa o painel de detalhes (data) atualizar
                return True
            time.sleep(0.06)
        return False

    def wait_near(self, region, target, other, timeout=4.0):
        """Espera a tela mostrar a foto `target` (e nao a `other`)."""
        t0 = time.time()
        while time.time() - t0 < timeout and not self.stop_flag.is_set():
            sg = grab_sig(region)
            if float(np.abs(sg - target).mean()) < float(np.abs(sg - other).mean()):
                time.sleep(0.15)
                return True
            time.sleep(0.1)
        return False

    def sharp_capture(self, rp, settle):
        """Captura a area da foto e espera ela ficar NITIDA: varias capturas, fica com a
        mais nitida. Termina depois de `settle` s, com a imagem parada e sem ganhar
        nitidez; se ainda parece mais borrada que as fotos anteriores, espera mais."""
        t0 = time.time()
        hist = self.sharp_hist
        ref = float(np.median(hist)) if len(hist) >= 3 else None
        best, best_sharp, prev, stable, no_gain = None, -1.0, None, 0, 0
        while True:
            frame = ImageGrab.grab(bbox=rp).convert("RGB")
            sh = sharpness(frame)
            sg = np.asarray(frame.convert("L").resize((24, 24), Image.BOX), dtype=np.int16)
            stable = stable + 1 if (prev is not None and float(np.abs(sg - prev).mean()) < 1.0) else 0
            prev = sg
            if best is None or sh > best_sharp * 1.05:
                best, best_sharp, no_gain = frame, sh, 0
            else:
                no_gain += 1
            el = time.time() - t0
            soft = ref is not None and best_sharp < 0.4 * ref
            if ((el >= settle and stable >= 2 and no_gain >= 2 and not soft)
                    or el > settle + 6 or self.stop_flag.is_set()):
                break
            time.sleep(0.2)
        hist.append(best_sharp)
        del hist[:-8]
        s48, s24 = frame_sigs(best)
        return best, s48, s24

    def read_date_screen(self, rd, engine):
        """Data escrita na area marcada da tela (ou None)."""
        try:
            img = ImageGrab.grab(bbox=rd).convert("RGB")
            if img.width < 900:
                img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
            return topmost_date(engine.items(img), date.today())
        except Exception:
            return None

    def decide_job(self, frame, dt, cfg):
        return self.decide(frame, frame.size, dt, cfg)

    def resolve(self, rec, viewer_at, cur24, pg, dl, cfg, forward=True):
        """Conclui a foto `rec`: se a leitura achou o carro, volta ate ela (caso a tela ja
        tenha passado), BAIXA o arquivo original e o coloca na lista. Devolve:
        'skip' (nao bateu), 'ok' (baixada e listada), 'lost' (perdeu a posicao no
        visualizador) ou 'nodl' (o download nao apareceu)."""
        try:
            dec = rec["fut"].result()
        except Exception as e:   # erro ao ler esta foto: registra e segue para a proxima
            dec = {"entries": [], "summary": f"erro ao ler ({type(e).__name__}: {e})"}
        rec["done"] = True
        self.q.put(("status", f"Foto {rec['n'] + 1} ({fmt_dt(rec['dt'], True)}): {dec['summary']}. "
                              f"Na lista: {len(self.results)}."))
        if not dec["entries"]:
            return "skip"
        steps, rp = max(0, viewer_at - rec["n"]), cfg["rp"]
        if steps:   # a tela ja passou para a proxima: volta a esta foto
            for _ in range(steps):
                self.go(pg, cfg, -1)
                time.sleep(0.25)
            if not self.wait_near(rp, rec["s24"], cur24):
                return "lost"
        self.q.put(("status", f"Foto {rec['n'] + 1} bate com as placas: baixando o arquivo..."))
        path = dl.fetch()
        if forward:
            self.refocus(pg, cfg)
            for _ in range(steps):
                self.go(pg, cfg, +1)
                time.sleep(0.25)
            if steps and not self.wait_near(rp, cur24, rec["s24"]):
                return "lost"
        if path is None:
            self.q.put(("status", "O download não apareceu. Pastas vigiadas: " + "; ".join(dl.folders)))
            return "nodl"
        if dl.found_folder and os.path.abspath(dl.found_folder) != os.path.abspath(cfg["dlfolder"] or "."):
            self.q.put(("setdl", dl.found_folder))   # o navegador salva em outra pasta: ajusta o campo
        h = file_hash(path)
        if h in self.known_hashes:
            self.safe_remove(path)
            self.q.put(("status", "Essa foto já estava na lista."))
            return "skip"
        origin = os.path.basename(path) + (" (data estimada)" if rec["est"] else "")
        for e in dec["entries"]:
            self.add_hit(e, path, rec["dt"], True, origin, h)
        self.q.put(("status", f"Foto {rec['n'] + 1} baixada e adicionada: {os.path.basename(path)} → "
                              + ", ".join(sorted({e['group'] for e in dec['entries']})) + "."))
        return "ok"

    def scan_screen(self, cfg):
        msg, alert, pool = "Parado.", None, None
        try:
            pg = self.get_pg()
            for n in range(COUNTDOWN, 0, -1):
                if self.stop_flag.is_set():
                    return
                self.q.put(("status", f"Iniciando em {n}s — clique na foto aberta no Drive e deixe o mouse "
                                      "parado (mouse no canto superior esquerdo = parar)"))
                time.sleep(1)
            with self.infer_lock:
                self.ensure_engines()
            date_ocr = self.get_date_ocr() if cfg["rd"] else None
            dl = Downloader(pg, default_download_folders(cfg["dlfolder"]), cfg["method"], cfg["point"],
                            self.cache_dir, self.stop_flag)
            pool = ThreadPoolExecutor(max_workers=1)   # le a foto N enquanto a tela troca para a N+1
            self.ctx = None
            limit, rp, reverse = cfg["limit"], cfg["rp"], cfg.get("reverse", False)
            end_same = cfg.get("end_same", END_SAME)
            pos = -1                      # numero da ultima foto nova vista
            nomove = old = errors = 0
            carry = last_s48 = last_s24 = pending = None
            first = True

            def check(st):
                """Reage ao resultado de resolve(): (parar?, mensagem, alerta)."""
                nonlocal errors
                if st == "lost":
                    return True, "Perdi a posição no visualizador.", (
                        "Não consegui voltar para a foto certa no visualizador do Drive "
                        "(a tela não reagiu às setas). Marque as setas › ‹ e inicie de novo.")
                if st == "ok":
                    errors = 0
                elif st == "nodl":
                    errors += 1
                    if errors >= MAX_DL_ERRORS:
                        return True, "Download não funcionou.", (
                            "O arquivo baixado não apareceu nas pastas vigiadas:\n  "
                            + "\n  ".join(dl.folders) + "\n\nConfira a pasta de downloads escolhida "
                            "(a mesma do navegador), o botão Baixar marcado (a janela do navegador não "
                            "pode ter mudado de lugar) e se o navegador não está perguntando onde salvar.")
                return False, None, None

            while not self.stop_flag.is_set():
                if pos >= MAX_SHOTS:
                    msg = "Limite de fotos atingido."
                    break
                if not first and nomove != 1:
                    self.go(pg, cfg, +1)
                first = False
                self.wait_change(rp, last_s24, 3.0 if nomove == 0 else 1.2)
                frame, s48, s24 = self.sharp_capture(rp, cfg["settle"])
                if self.stop_flag.is_set():
                    break
                if last_s48 is not None and float(np.abs(s48 - last_s48).mean()) < SAME_IMG:
                    nomove += 1       # a tela nao trocou de foto
                    if pending is not None and not pending["done"]:
                        stop, m_, a_ = check(self.resolve(pending, pending["n"], None, pg, dl, cfg))
                        if stop:
                            msg, alert = m_, a_
                            break
                    if nomove >= end_same:
                        msg = "A foto não mudou várias vezes seguidas."
                        alert = (f"A foto ficou igual {end_same} vezes seguidas, mesmo passando para a próxima.\n\n"
                                 "Pode ser o fim da galeria, ou o Drive não está recebendo o comando "
                                 "(clique na foto do Drive ou marque as setas › ‹ e inicie de novo).")
                        break
                    self.q.put(("status", f"A foto não mudou ({nomove}/{end_same}); tentando de novo..."))
                    continue
                nomove, last_s48, last_s24, pos = 0, s48, s24, pos + 1
                self.stats["fotos"] = pos + 1
                sdate = self.read_date_screen(cfg["rd"], date_ocr) if date_ocr else None

                if pending is not None and not pending["done"]:   # foto anterior: baixa se bateu
                    stop, m_, a_ = check(self.resolve(pending, pos, s24, pg, dl, cfg))
                    if stop:
                        msg, alert = m_, a_
                        break
                pending = None

                if sdate:
                    pdate, est, carry = sdate, False, sdate
                else:
                    pdate, est = carry, bool(carry)
                too_far = bool(limit and pdate and ((pdate > limit) if reverse else (pdate < limit)))
                if sdate:   # so a data lida na tela confirma o limite
                    old = old + 1 if too_far else 0
                if too_far:
                    if old >= 2:   # confirma com 2 fotos seguidas (evita data mal lida)
                        msg = "Data limite alcançada."
                        break
                    self.q.put(("status", f"Foto {pos + 1} é de {pdate:%d/%m/%Y} (além do limite); conferindo..."))
                    continue
                dt = datetime(pdate.year, pdate.month, pdate.day) if pdate else None
                pending = {"n": pos, "fut": pool.submit(self.decide_job, frame, dt, cfg),
                           "s24": s24, "dt": dt, "est": est, "done": False}
            if pending is not None and not pending["done"] \
                    and (not self.stop_flag.is_set() or last_s24 is None or pos == pending["n"]):
                self.resolve(pending, pos, last_s24, pg, dl, cfg, forward=False)   # ultima foto
        except StopScan as e:
            msg = str(e)
        except FatalError as e:
            msg, alert = "Varredura interrompida.", str(e)
        except Exception as e:
            msg, alert = "Erro na varredura.", f"{type(e).__name__}: {e}"
        finally:
            if pool:
                pool.shutdown(wait=True)   # termina de ler as fotos ja capturadas
            self.q.put(("scan_done", msg, alert))

    # --------------------------- adicionar a foto atual (botao / atalho) e teste
    def add_current(self):
        """Baixa a foto que esta aberta agora e a coloca na lista."""
        self.run_manual(test=False)

    def test_once(self):
        """Faz um ciclo (data + download + leitura) sem adicionar nada, para calibrar."""
        self.run_manual(test=True)

    def run_manual(self, test):
        if self.scanning:
            self.status.set("Pare a varredura antes de adicionar fotos manualmente.")
            return
        if self.manual_busy or not self.need_screen_setup():
            return
        req = self.requested()
        if test and not req:
            messagebox.showwarning("Placas", "Informe ao menos uma placa para o teste.")
            return
        self.manual_busy = True
        self.status.set("Testando..." if test else "Adicionando a foto atual...")
        threading.Thread(target=self.manual_worker, daemon=True,
                         args=(self.snapshot_cfg(req, None), test)).start()

    def manual_worker(self, cfg, test):
        path, keep = None, False
        try:
            pg = self.get_pg()
            with self.infer_lock:
                self.ensure_engines()
            engine = self.get_date_ocr() if cfg["rd"] else None
            sdate = self.read_date_screen(cfg["rd"], engine) if engine else None
            screen_res = ""
            if test:   # como a varredura le: na tela, depois de esperar a foto ficar nitida
                frame, _a, _b = self.sharp_capture(cfg["rp"], cfg["settle"])
                dt0 = datetime(sdate.year, sdate.month, sdate.day) if sdate else None
                t1 = time.time()
                screen_res = self.decide(frame, frame.size, dt0, cfg, dry=True)["summary"]
                screen_res = f"na TELA: {screen_res} ({time.time() - t1:.1f} s); "
            dl = Downloader(pg, default_download_folders(cfg["dlfolder"]), cfg["method"], cfg["point"],
                            self.cache_dir, self.stop_flag)
            path = dl.fetch()
            if not path:
                raise RuntimeError("O download não apareceu. Pastas vigiadas:\n  " + "\n  ".join(dl.folders) +
                                   "\n\nConfira o botão Baixar marcado, a pasta de downloads e se o "
                                   "navegador não pergunta onde salvar.")
            if dl.found_folder and os.path.abspath(dl.found_folder) != os.path.abspath(cfg["dlfolder"] or "."):
                self.q.put(("setdl", dl.found_folder))
            h = file_hash(path)
            if h in self.known_hashes and not test:
                self.q.put(("status", "Esta foto já está na lista."))
                return
            pdate = sdate or exif_date(path)
            dt = datetime(pdate.year, pdate.month, pdate.day) if pdate else None
            t0 = time.time()
            res = self.process_photo(path, dt, True, cfg, own_file=True, force=not test,
                                     fhash=h, origin=os.path.basename(path), dry=test, beep=True)
            if test:
                kb = os.path.getsize(path) // 1024
                self.q.put(("status", f"TESTE — data: {fmt_dt(dt, True)}{'' if sdate else ' (da foto)' if pdate else ''}; "
                                      f"{screen_res}no ARQUIVO baixado ({os.path.basename(path)}, {kb} KB): "
                                      f"{res} ({time.time() - t0:.1f} s)."))
            else:
                self.q.put(("status", f"Foto adicionada — {res}."))
                keep = True   # agora pertence a lista
        except StopScan as e:
            self.q.put(("status", str(e)))
        except FatalError as e:
            self.q.put(("warn", str(e)))
        except Exception as e:
            self.q.put(("warn", f"Não consegui {'testar' if test else 'adicionar a foto atual'}:\n\n{e}"))
        finally:
            if path and not keep:
                self.safe_remove(path)   # teste, repetida ou erro: nao deixa lixo no cache
            self.q.put(("manual_done",))

    # ------------------------------------------------------------- atalho
    def start_hotkey(self):
        """Atalho global. Windows: RegisterHotKey (a tecla nao chega ao navegador);
        outros sistemas: pynput; sem nada disso, so com esta janela em foco."""
        if sys.platform.startswith("win"):
            try:
                self.hk = WinHotkey(lambda: self.hotkey_cfg if self.hotkey_active else "",
                                    lambda: self.q.put(("hotkey",)),
                                    lambda m: self.q.put(("status", m)))
                self.hk.start()
                return
            except Exception:
                pass
        try:
            from pynput import keyboard

            def on_press(key):
                if key_matches(self.hotkey_cfg, getattr(key, "char", None),
                               getattr(key, "name", None), getattr(key, "vk", None)):
                    self.q.put(("hotkey",))

            self.hk = keyboard.Listener(on_press=on_press)
            self.hk.daemon = True
            self.hk.start()
        except Exception:
            def tk_key(e):
                if key_matches(self.hotkey_cfg, e.char or None, (e.keysym or "").lower(), None):
                    self.on_hotkey()

            self.bind_all("<KeyPress>", tk_key)
            self.status.set("Atalho só funciona com esta janela em foco (para atalho global: pip install pynput).")

    def on_hotkey(self):
        if not self.hotkey_active:
            return
        try:
            w = self.focus_get()
        except Exception:
            w = None
        if isinstance(w, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox, ttk.Spinbox)):
            return   # esta digitando nesta janela
        self.add_current()

    # ------------------------------------------------------------- resultado
    def handle_msg(self, m):
        k = m[0]
        if k == "hit":
            if m[1].pop("beep", False):
                self.bell()
            self.add_result(m[1])
        elif k == "progress":
            self.progress["maximum"] = max(m[2], 1)
            self.progress["value"] = m[1]
            self.status.set(f"Analisando {m[1]}/{m[2]}: {m[3]}")
        elif k == "status":
            self.status.set(m[1])
        elif k == "setdl":
            self.dlfolder_var.set(m[1])
        elif k == "shared":
            if m[3]:
                self.shared_status.set(f"sem acesso ao documento ({str(m[3])[:70]}): usando o histórico local; "
                                       "será enviado quando voltar")
            else:
                self.shared_status.set(f"sincronizado às {datetime.now():%H:%M}: {m[1]} registro(s), "
                                       f"{m[2]} placa(s) pendente(s)")
        elif k == "warn":
            messagebox.showwarning("Aviso", m[1])
        elif k == "hotkey":
            self.on_hotkey()
        elif k == "manual_done":
            self.manual_busy = False
        elif k == "scan_done":
            self.scanning = False
            self.set_running(False)
            self._dirty = True
            rec = self.finish_run(m[1])
            nao = rec["nao_encontradas"] if rec else []
            self.status.set(f"{m[1]} {len(self.results)} foto(s) na lista."
                            + (f" NÃO encontradas: {', '.join(nao)}." if nao else ""))
            if m[2] and rec:
                messagebox.showwarning("Busca parou", m[2] + "\n\n" + not_found_text(rec))
            elif m[2]:
                messagebox.showwarning("Busca parou", m[2])
            elif nao:
                messagebox.showinfo("Placas não encontradas", not_found_text(rec))

    def poll(self):
        """Recebe as mensagens das threads. Um erro numa mensagem nunca derruba o laco."""
        try:
            try:
                while True:
                    m = self.q.get_nowait()
                    try:
                        self.handle_msg(m)
                    except Exception as e:
                        self.status.set(f"Erro ao processar '{m[0]}': {type(e).__name__}: {e}")
            except queue.Empty:
                pass
            if self._dirty and time.time() - self._last_refresh > 1.5:
                try:
                    self.refresh_list()
                except Exception as e:
                    self._dirty = False
                    self.status.set(f"Erro ao montar a lista: {type(e).__name__}: {e}")
        finally:
            self.after(150, self.poll)

    def add_result(self, r):
        if r["key"] in self.seen:
            return
        self.seen.add(r["key"])
        if r.get("hash"):
            self.known_hashes.add(r["hash"])
        r["run_id"] = self.run_id
        r["photo"] = ImageTk.PhotoImage(r["thumb"])
        r["name_var"] = tk.StringVar(value=r["plate"])
        r["sel_var"] = tk.BooleanVar(value=True)
        self.results.append(r)
        self._dirty = True

    def sorted_results(self):
        return sorted(self.results, key=lambda r: (r["plate"] == NO_PLATE, r["plate"],
                                                   r["dt"] or datetime.max))

    def refresh_list(self):
        self._dirty = False
        self._last_refresh = time.time()
        ypos = self.canvas.yview()[0]
        for w in self.inner.winfo_children():
            w.destroy()

        heads = ("Salvar", "Foto", "Grupo (placa)", "Leitura", "Data", "Origem", "Nome do arquivo", "", "Excluir")
        for c, t in enumerate(heads):
            tk.Label(self.inner, text=t, font=("Segoe UI", 9, "bold"), anchor="w",
                     bg="#eeeeee").grid(row=0, column=c, sticky="ew", padx=1, pady=1,
                                        ipadx=4, ipady=2)
        row = 1
        items = self.sorted_results()
        total = Counter(r["plate"] for r in items)
        groups = sorted({r["plate"] for r in items} | set(self.requested()) | {NO_PLATE})
        current = None
        for r in items:
            if r["plate"] != current:
                current = r["plate"]
                tk.Label(self.inner, anchor="w", bg="#dde6f3",
                         font=("Segoe UI", 10, "bold"),
                         text=f"  {current if current == NO_PLATE else 'PLACA ' + current}  —  {total[current]} foto(s)").grid(
                    row=row, column=0, columnspan=9, sticky="ew", pady=(8, 2))
                row += 1
            ttk.Checkbutton(self.inner, variable=r["sel_var"]).grid(row=row, column=0, padx=6)
            lb = tk.Label(self.inner, image=r["photo"], cursor="hand2")
            lb.grid(row=row, column=1, padx=4, pady=2)
            lb.bind("<Button-1>", lambda e, r=r: self.preview(r))
            cb = ttk.Combobox(self.inner, values=groups, width=11, font=("Consolas", 10, "bold"))
            cb.set(r["plate"])
            cb.grid(row=row, column=2, padx=8)
            cb.bind("<<ComboboxSelected>>", lambda e, r=r, cb=cb: self.move_to_group(r, cb.get()))
            cb.bind("<Return>", lambda e, r=r, cb=cb: self.move_to_group(r, cb.get()))
            for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):   # rolar a lista nao troca o grupo
                cb.bind(ev, lambda e: (self.wheel(e), "break")[1])
            cost = r.get("cost") or 0
            read = r.get("read") or "—"
            if r.get("assoc"):
                txt, color = read, "#b26a00"
            elif cost:
                txt, color = f"{read}  (≈ dif. {cost:g})", "#b00020"
            else:
                txt, color = read, "#1b5e20" if r.get("read") else "#555555"
            ttk.Label(self.inner, text=txt, foreground=color).grid(row=row, column=3, padx=8)
            ttk.Label(self.inner, text=fmt_dt(r["dt"], r["date_only"])).grid(row=row, column=4, padx=8)
            o = r["origin"]
            ttk.Label(self.inner, text=o if len(o) <= 30 else o[:27] + "...").grid(
                row=row, column=5, padx=8, sticky="w")
            ttk.Entry(self.inner, textvariable=r["name_var"], width=36).grid(
                row=row, column=6, padx=(8, 0), sticky="w")
            ttk.Label(self.inner, text=r["ext"]).grid(row=row, column=7, padx=(2, 12), sticky="w")
            ttk.Button(self.inner, text="✕", width=3,
                       command=lambda r=r: self.remove_result(r)).grid(row=row, column=8, padx=6)
            row += 1
        self.sync_scroll()
        self.canvas.yview_moveto(ypos)

    def preview(self, r):
        try:
            im = Image.open(r["path"]) if r["path"] else Image.open(io.BytesIO(r["data"]))
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((min(1000, self.winfo_screenwidth() - 80), min(700, self.winfo_screenheight() - 140)))
        except Exception as e:
            messagebox.showerror("Prévia", str(e))
            return
        top = tk.Toplevel(self)
        top.title(f"{r['plate']} — {fmt_dt(r['dt'], r['date_only'])}")
        ph = ImageTk.PhotoImage(im)
        lb = tk.Label(top, image=ph)
        lb.image = ph
        lb.pack()

    # ---------------------------------------------------------------- salvar
    def save_all(self):
        dest = self.dest_var.get().strip()
        if not dest or not os.path.isdir(dest):
            messagebox.showwarning("Destino", "Escolha uma pasta de destino válida.")
            return
        items = [r for r in self.sorted_results() if r["sel_var"].get()]
        if not items:
            messagebox.showinfo("Salvar", "Nenhuma foto marcada.")
            return
        used = {f.lower() for f in os.listdir(dest)}
        counts, saved, empty, errors = {}, [], 0, []
        for r in items:
            base = clean_name(r["name_var"].get(), r["ext"])
            if not base:
                empty += 1
                continue
            name = unique_name(base, r["ext"], counts, used)
            target = os.path.join(dest, name)
            try:
                if r["path"]:
                    shutil.copy2(r["path"], target)
                else:
                    with open(target, "wb") as f:
                        f.write(r["data"])
                saved.append({"origem": r["path"] or "", "arquivo": target, "grupo": r["plate"],
                              "data": fmt_dt(r["dt"], r["date_only"])})
            except Exception as e:
                errors.append(f"{name}: {e}")
        req = self.requested()
        found, nao = plate_status(items, req) if req else ({}, [])
        report = ""
        if saved and self.report_var.get():
            rp = os.path.join(dest, f"relatorio_busca_{datetime.now():%Y%m%d_%H%M%S}.txt")
            try:
                with open(rp, "w", encoding="utf-8") as f:
                    f.write(build_report(req, found, nao, saved, dest))
                report = os.path.basename(rp)
            except OSError as e:
                errors.append(f"relatório: {e}")
        if saved:
            self.add_record({"tipo": "salvamento", "quando": datetime.now().isoformat(timespec="seconds"),
                             "destino": dest, "arquivos": saved, "placas": req, "nao_encontradas": nao})
        self.save_config()
        msg = f"{len(saved)} foto(s) salva(s) em:\n{dest}"
        if report:
            msg += f"\nRelatório: {report}"
        if empty:
            msg += f"\n\n{empty} sem nome digitado (não salvas)."
        if nao:
            msg += "\n\nPlacas solicitadas SEM foto na lista:\n    " + ", ".join(nao)
        if errors:
            msg += "\n\nErros:\n" + "\n".join(errors[:8])
        messagebox.showinfo("Salvar", msg)

    # ------------------------------------------------ configuracao e historico
    def refresh_region_labels(self):
        def box(r):
            return f"{r[2] - r[0]}×{r[3] - r[1]} px em ({r[0]}, {r[1]})"
        self.photo_var.set(box(self.region_photo) if self.region_photo else "não selecionada (obrigatório)")
        self.date_var.set(box(self.region_date) if self.region_date else "não selecionada (recomendado)")
        self.dl_var.set(f"marcado em {self.dl_point} — não mova a janela do navegador"
                        if self.dl_point else "não marcado")
        self.arrows_var.set(("marcadas: › " + str(self.next_pt) + (f"  ‹ {self.prev_pt}" if self.prev_pt else "  (‹ usa o teclado)"))
                            if self.next_pt else "não marcadas (usa o teclado)")

    def collect_config(self):
        vars_ = {}
        for name in CONFIG_VARS:
            try:
                vars_[name] = getattr(self, name).get()
            except Exception:
                pass
        lst = lambda v: list(v) if v else None
        return {"versao": 1, "salvo_em": datetime.now().isoformat(timespec="seconds"),
                "tela": [self.winfo_screenwidth(), self.winfo_screenheight()], "vars": vars_,
                "area_foto": lst(self.region_photo), "area_data": lst(self.region_date),
                "botao_baixar": lst(self.dl_point), "seta_proxima": lst(self.next_pt),
                "seta_anterior": lst(self.prev_pt), "placas": self.txt.get("1.0", "end").strip()}

    def save_config(self):
        try:
            save_json(self.cfg_path, self.collect_config())
        except Exception as e:
            self.status.set(f"Não consegui salvar a configuração: {e}")

    def load_config(self):
        cfg = load_json(self.cfg_path, None)
        if not isinstance(cfg, dict):
            return
        allowed = {"method_var": METHODS, "dir_var": DIRS, "prec_var": list(PRECISION),
                   "sim_var": list(SIM_LEVELS)}
        for name, val in (cfg.get("vars") or {}).items():
            var = getattr(self, name, None)
            if var is None or not hasattr(var, "set") or (name in allowed and val not in allowed[name]):
                continue
            try:
                var.set(val)
            except Exception:
                pass
        same = cfg.get("tela") == [self.winfo_screenwidth(), self.winfo_screenheight()]
        tup = lambda v, n: tuple(int(x) for x in v) if (isinstance(v, list) and len(v) == n) else None
        marked = any(cfg.get(k) for k in ("area_foto", "area_data", "botao_baixar", "seta_proxima"))
        if same:
            self.region_photo, self.region_date = tup(cfg.get("area_foto"), 4), tup(cfg.get("area_data"), 4)
            self.dl_point, self.next_pt = tup(cfg.get("botao_baixar"), 2), tup(cfg.get("seta_proxima"), 2)
            self.prev_pt = tup(cfg.get("seta_anterior"), 2)
        self.refresh_region_labels()
        if cfg.get("placas"):
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", cfg["placas"])
        if marked and not same:
            self.status.set("A resolução da tela mudou desde a última vez: remarque as áreas e o botão Baixar.")
        else:
            self.status.set(f"Configuração anterior carregada ({fmt_iso(cfg.get('salvo_em'))}).")

    def begin_run(self, req, limit):
        tol, prec, sim = self.read_opts()
        screen = self.src.get() == "screen"
        self.run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.run = {"tipo": "busca", "id": self.run_id,
                    "inicio": datetime.now().isoformat(timespec="seconds"),
                    "modo": "tela" if screen else "pasta",
                    "pasta": "" if screen else self.folder_var.get().strip(),
                    "direcao": self.dir_var.get() if screen else "",
                    "limite": limit.strftime("%d/%m/%Y") if limit else "",
                    "placas": list(req), "tolerancia": tol, "precisao": prec, "agrupar": sim}
        self.stats = {"fotos": 0}
        self.save_config()

    def finish_run(self, motivo):
        """Grava a busca no historico e devolve o registro (com as placas nao encontradas)."""
        rec = self.run
        self.run, self.run_id = None, None
        if not rec:
            return None
        items = [r for r in self.results if r.get("run_id") == rec["id"]]
        found, nao = plate_status(items, rec["placas"])
        rec.update({"fim": datetime.now().isoformat(timespec="seconds"), "motivo": motivo,
                    "fotos_lidas": self.stats.get("fotos", 0), "fotos_listadas": len(items),
                    "encontradas": {p: [result_row(r) for r in rs] for p, rs in found.items()},
                    "nao_encontradas": nao})
        rec["run"] = rec.pop("id", None)   # o id passa a ser unico entre as copias do programa
        self.add_record(rec)
        return rec

    def add_record(self, rec):
        """Grava um registro no historico local e o envia ao documento compartilhado."""
        rec["id"] = rec.get("id") or new_id()
        rec.setdefault("origem", who())
        rec.setdefault("programa", PROGRAM_VERSION)
        try:
            append_jsonl(self.hist_path, rec)
        except OSError as e:
            self.status.set(f"Não consegui gravar o histórico: {e}")
        self.sync_now()

    def sync_now(self):
        path = self.shared_var.get().strip()
        if path:
            threading.Thread(target=self._sync_worker, args=(path,), daemon=True).start()

    def _sync_worker(self, path):
        with self.sync_lock:
            try:
                local = load_local(self.hist_path)
            except Exception:
                local = []
            recs, err = SharedDoc(path).merge_write(local)
            pend = pending_plates(recs or local)
            self.q.put(("shared", len(recs or local), len(pend), err))

    def all_records(self):
        """Historico local + documento compartilhado (e copias de conflito), sem repeticoes."""
        recs = {}
        try:
            for r in load_local(self.hist_path):
                recs[r["id"]] = r
        except Exception:
            pass
        path = self.shared_var.get().strip()
        if path:
            try:
                recs.update(SharedDoc(path).read())
            except Exception:
                pass
        return sorted(recs.values(), key=rec_time)

    def pick_shared(self):
        cur = self.shared_var.get().strip()
        p = filedialog.asksaveasfilename(
            title="Documento compartilhado (escolha o arquivo existente ou crie um novo)",
            defaultextension=".json", initialfile=os.path.basename(cur) or SHARED_NAME,
            initialdir=os.path.dirname(cur) or data_dir(), confirmoverwrite=False,
            filetypes=[("Documento compartilhado (JSON)", "*.json")])
        if p:
            self.shared_var.set(p)
            self.save_config()
            self.sync_now()

    def show_history(self):
        recs = self.all_records()
        top = tk.Toplevel(self)
        top.title("Histórico e placas pendentes (documento compartilhado)")
        top.geometry(f"{min(1060, self.winfo_screenwidth() - 40)}x{min(700, self.winfo_screenheight() - 100)}+30+30")
        nb = ttk.Notebook(top)
        nb.pack(fill="both", expand=True, padx=6, pady=6)
        tab1, tab2 = ttk.Frame(nb), ttk.Frame(nb)
        nb.add(tab1, text="Histórico")
        nb.add(tab2, text="Placas pendentes")

        # ---------------- aba 1: histórico
        cols = ("quando", "tipo", "origem", "fotos", "placas", "ok", "nao", "motivo")
        heads = ("Quando", "Tipo", "Origem (PC/usuário)", "Fotos lidas", "Placas", "Encontradas", "Não encontradas", "Como terminou")
        widths = (120, 80, 150, 70, 55, 85, 105, 300)
        fr = ttk.Frame(tab1)
        fr.pack(fill="x", padx=6, pady=(6, 0))
        tree = ttk.Treeview(fr, columns=cols, show="headings", height=9)
        for c, h, w in zip(cols, heads, widths):
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="w")
        vs = ttk.Scrollbar(fr, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vs.set)
        tree.pack(side="left", fill="x", expand=True)
        vs.pack(side="left", fill="y")
        for i in reversed(range(len(recs))):
            r = recs[i]
            tipo, org = r.get("tipo", ""), r.get("origem", "")
            if tipo == "salvamento":
                vals = (fmt_iso(r.get("quando")), "salvamento", org, "", len(r.get("placas", [])), "",
                        len(r.get("nao_encontradas", [])), f"{len(r.get('arquivos', []))} arquivo(s) salvo(s)")
            elif tipo == "busca":
                vals = (fmt_iso(r.get("inicio")), "busca", org, r.get("fotos_lidas", 0), len(r.get("placas", [])),
                        len(r.get("encontradas") or {}), len(r.get("nao_encontradas") or []), r.get("motivo", ""))
            elif tipo == "pedido":
                vals = (fmt_iso(r.get("quando")), "pedido", org, "", len(r.get("placas", [])), "", "",
                        ", ".join(r.get("placas", []))[:80])
            elif tipo == "ajuste":
                vals = (fmt_iso(r.get("quando")), "ajuste", org, "", 1, "", "", f"{r.get('placa')}: {r.get('acao')}")
            else:
                vals = (rec_time(r), tipo or "?", org, "", "", "", "", "(registro de outra versão)")
            tree.insert("", "end", iid=str(i), values=vals)
        tf = ttk.Frame(tab1)
        tf.pack(fill="both", expand=True, padx=6, pady=6)
        detail = tk.Text(tf, wrap="word", font=("Consolas", 10))
        ds = ttk.Scrollbar(tf, orient="vertical", command=detail.yview)
        detail.configure(yscrollcommand=ds.set)
        detail.pack(side="left", fill="both", expand=True)
        ds.pack(side="left", fill="y")
        detail.insert("1.0", "Selecione um registro acima para ver os detalhes."
                      if recs else "Ainda não há histórico. Ele é gravado a cada busca e a cada salvamento.")

        def current():
            sel = tree.selection()
            return recs[int(sel[0])] if sel else None

        def show(_e=None):
            r = current()
            detail.delete("1.0", "end")
            if r:
                detail.insert("1.0", history_text(r))

        def use_missing():
            r = current()
            nao = (r or {}).get("nao_encontradas") or []
            if not nao:
                messagebox.showinfo("Histórico", "Selecione uma busca que tenha placas não encontradas.", parent=top)
                return
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", "\n".join(nao))
            self.status.set(f"{len(nao)} placa(s) não encontrada(s) carregada(s) como solicitadas.")
            top.destroy()

        def export():
            r = current()
            if not r or r.get("tipo") != "busca":
                messagebox.showinfo("Histórico", "Selecione uma busca para exportar.", parent=top)
                return
            path = filedialog.asksaveasfilename(parent=top, defaultextension=".csv", initialfile="busca_placas.csv",
                                                filetypes=[("CSV (Excel)", "*.csv")])
            if path:
                try:
                    write_csv(path, history_rows(r))
                    messagebox.showinfo("Histórico", f"Exportado:\n{path}", parent=top)
                except OSError as e:
                    messagebox.showerror("Histórico", str(e), parent=top)

        tree.bind("<<TreeviewSelect>>", show)
        bf = ttk.Frame(tab1)
        bf.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(bf, text="Usar as não encontradas como solicitadas", command=use_missing).pack(side="left")
        ttk.Button(bf, text="Exportar busca (CSV)...", command=export).pack(side="left", padx=6)
        ttk.Button(bf, text="Abrir pasta do documento",
                   command=lambda: open_folder(os.path.dirname(self.shared_var.get().strip()) or data_dir())).pack(side="left")

        # ---------------- aba 2: placas pendentes (compartilhadas)
        ttk.Label(tab2, foreground="#555555", wraplength=1000, justify="left",
                  text="Pendente = placa já pedida (em uma busca ou como pedido) e ainda não lida em nenhuma foto, "
                       "por qualquer cópia do programa que use o mesmo documento. Quando alguma cópia encontra a placa, "
                       "ela deixa de ser pendente para todas.").pack(fill="x", padx=8, pady=(8, 2))
        cols2 = ("placa", "estado", "pedida", "por", "buscas")
        heads2 = ("Placa", "Situação", "Pedida pela 1ª vez em", "Pedida por", "Nº de pedidos")
        fr2 = ttk.Frame(tab2)
        fr2.pack(fill="both", expand=True, padx=6, pady=4)
        tree2 = ttk.Treeview(fr2, columns=cols2, show="headings", selectmode="extended", height=14)
        for c, h, w in zip(cols2, heads2, (130, 130, 170, 260, 110)):
            tree2.heading(c, text=h)
            tree2.column(c, width=w, anchor="w")
        vs2 = ttk.Scrollbar(fr2, orient="vertical", command=tree2.yview)
        tree2.configure(yscrollcommand=vs2.set)
        tree2.pack(side="left", fill="both", expand=True)
        vs2.pack(side="left", fill="y")
        only = tk.BooleanVar(value=True)
        labels = {"pendente": "pendente", "encontrada": "encontrada", "fechada": "resolvida/removida"}

        def fill2():
            info = pending_state(self.all_records())
            for iid in tree2.get_children():
                tree2.delete(iid)
            for p, i in sorted(info.items(), key=lambda kv: kv[1]["pedida_em"] or ""):
                if only.get() and i["estado"] != "pendente":
                    continue
                tree2.insert("", "end", iid=p, values=(p, labels.get(i["estado"], i["estado"]),
                                                      fmt_iso(i["pedida_em"]), i["pedida_por"], i["buscas"]))

        def chosen():
            sel = list(tree2.selection())
            return sel or list(tree2.get_children())

        def use_chosen():
            plates = [p for p in chosen()]
            if not plates:
                messagebox.showinfo("Pendentes", "Não há placas na lista.", parent=top)
                return
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", "\n".join(plates))
            self.status.set(f"{len(plates)} placa(s) pendente(s) carregada(s) como solicitadas.")
            top.destroy()

        def adjust(acao):
            sel = list(tree2.selection())
            if not sel:
                messagebox.showinfo("Pendentes", "Selecione uma ou mais placas na lista.", parent=top)
                return
            for p in sel:
                self.add_record({"tipo": "ajuste", "placa": p, "acao": acao,
                                 "quando": datetime.now().isoformat(timespec="seconds")})
            fill2()

        entry_var = tk.StringVar()

        def add_pending():
            plates = parse_plates(entry_var.get())
            if not plates:
                return
            self.add_record({"tipo": "pedido", "placas": plates,
                             "quando": datetime.now().isoformat(timespec="seconds")})
            entry_var.set("")
            fill2()

        bf2 = ttk.Frame(tab2)
        bf2.pack(fill="x", padx=6, pady=2)
        ttk.Button(bf2, text="Usar como solicitadas (selecionadas ou todas)", command=use_chosen).pack(side="left")
        ttk.Button(bf2, text="Marcar como resolvida", command=lambda: adjust("resolvida")).pack(side="left", padx=6)
        ttk.Button(bf2, text="Remover da lista", command=lambda: adjust("removida")).pack(side="left")
        ttk.Button(bf2, text="Reabrir", command=lambda: adjust("reaberta")).pack(side="left", padx=6)
        ttk.Checkbutton(bf2, text="mostrar só pendentes", variable=only, command=fill2).pack(side="left", padx=10)
        bf3 = ttk.Frame(tab2)
        bf3.pack(fill="x", padx=6, pady=(2, 8))
        ttk.Label(bf3, text="Adicionar placas pendentes (separe por vírgula ou linha):").pack(side="left")
        ttk.Entry(bf3, textvariable=entry_var, width=40).pack(side="left", padx=6)
        ttk.Button(bf3, text="Adicionar", command=add_pending).pack(side="left")
        fill2()
        ttk.Button(top, text="Fechar", command=top.destroy).pack(side="right", padx=8, pady=(0, 8))

    def on_close(self):
        if self.results and not messagebox.askyesno(
                "Sair", f"Há {len(self.results)} foto(s) na lista que ainda não foram salvas.\nSair mesmo?"):
            return
        self.save_config()
        self.stop_flag.set()
        hk = getattr(self, "hk", None)
        try:
            if isinstance(hk, WinHotkey):
                hk.stop.set()
            elif hk is not None:
                hk.stop()
        except Exception:
            pass
        shutil.rmtree(self.cache_dir, ignore_errors=True)
        self.destroy()


def download_models():
    """Usado pelo instalador (--baixar-modelos): carrega o OCR e o leitor de placas, o que
    baixa os modelos na primeira vez, e informa se cada um funcionou."""
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    print("Carregando o OCR...")
    e = OCREngine()
    print("  OCR:", e.kind if e.kind else "FALHOU - " + "; ".join(e.errors))
    print("Carregando o leitor de placas (baixa os modelos na primeira vez; precisa de internet)...")
    d = PlateDetector()
    print("  leitor de placas:", d.info if d.ok else "FALHOU - " + d.error)
    return e.kind is not None and d.ok


def main():
    if "--baixar-modelos" in sys.argv:
        raise SystemExit(0 if download_models() else 1)
    try:
        App().mainloop()
    except Exception:
        _fatal("Localizador de Placas — erro ao abrir", traceback.format_exc())
        raise SystemExit(1)


if __name__ == "__main__":
    main()
